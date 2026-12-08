import uvicorn
import os
import secrets
import logging
from pathlib import Path
from dotenv import load_dotenv
from fastapi import FastAPI, Request, Depends, Form, UploadFile, File, WebSocket, WebSocketDisconnect, HTTPException
from fastapi.responses import RedirectResponse, HTMLResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware
from sqlalchemy.orm import Session
from database import Base, engine, get_db, SessionLocal
from models import User, RepairRequest, AuditLog
from hatch import hash_password, verify_password
from notifications import send_telegram_message

app = FastAPI(title="Сервіс ремонту техніки")

load_dotenv()

#Налаштування папок і журналу
BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "uploads"
BACKUP_DIR = BASE_DIR / "backups"
UPLOAD_DIR.mkdir(exist_ok=True)
BACKUP_DIR.mkdir(exist_ok=True)
logging.basicConfig(filename=BASE_DIR / "actions.log",level=logging.INFO,format="%(asctime)s %(levelname)s %(message)s")
STATUSES = ["Нова", "Прийнята", "У ремонті", "Очікує запчастини", "Завершена", "Відхилена"]
ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
MAX_FILE_SIZE = 5 * 1024 * 1024

class ConnectionManager:
    def __init__(self):
        self.connections: dict[int, list[WebSocket]] = {}

    async def connect(self, websocket: WebSocket, user_id: int):
        await websocket.accept()
        self.connections.setdefault(user_id, []).append(websocket)

    def disconnect(self, websocket: WebSocket, user_id: int):
        user_connections = self.connections.get(user_id, [])
        if websocket in user_connections:
            user_connections.remove(websocket)
        if not user_connections:
            self.connections.pop(user_id, None)

    async def notify_user(self, user_id: int, message: dict):
        disconnected = []
        for connection in self.connections.get(user_id, []):
            try:
                await connection.send_json(message)
            except Exception:
                disconnected.append(connection)
        for connection in disconnected:
            self.disconnect(connection, user_id)
manager = ConnectionManager()

def log_action(db: Session, user_id: int | None, action: str):
    db.add(AuditLog(user_id=user_id, action=action))
    db.commit()
    logging.info("user_id=%s action=%s", user_id, action)

def current_user(request: Request, db: Session):
    user_id = request.session.get("user_id")
    if not user_id:
        return None
    return db.get(User, user_id)

def require_user(request: Request, db: Session):
    user = current_user(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Потрібно вхід в систему")
    return user

def require_admin(request: Request, db: Session):
    user = require_user(request, db)
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="У тебе немає прав")
    return user

def check_csrf(request: Request, token: str):
    saved = request.session.get("csrf_token")
    if not saved or not secrets.compare_digest(saved, token):
        raise HTTPException(status_code=403, detail="Помилка CSRF перевірки")

def csrf_token(request: Request) -> str:
    if "csrf_token" not in request.session:
        request.session["csrf_token"] = secrets.token_urlsafe(32)
    return request.session["csrf_token"]

app = FastAPI(title="Сервіс ремонту техніки")

@app.on_event("startup")
def startup():
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        admin_name = os.getenv("ADMIN_USERNAME", "admin")
        admin_password = os.getenv("ADMIN_PASSWORD", "ChangeMe123!")
        admin = db.query(User).filter(User.username == admin_name).first()
        if not admin:
            db.add(User(username=admin_name,
                email="admin@example.com",
                password_hash=hash_password(admin_password),
                role="admin"))
            db.commit()

app.add_middleware(SessionMiddleware,
    secret_key=os.getenv("SECRET_KEY", "development-secret-change-me"),
    same_site="lax",
    https_only=False)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")
templates = Jinja2Templates(directory=BASE_DIR / "templates")


@app.get("/", response_class=HTMLResponse)
def home(request: Request, db: Session = Depends(get_db)):
    user = current_user(request, db)
    return templates.TemplateResponse(request=request,
        name="index.html",
        context={"user": user,"csrf": csrf_token(request)})

@app.get("/register", response_class=HTMLResponse)
def register_page(request: Request):
    return templates.TemplateResponse(request=request,name="register.html",context={"csrf": csrf_token(request),"error": None})

@app.post("/register")
def register(request: Request,username: str = Form(),email: str = Form(),password: str = Form(),telegram_chat_id: str = Form(""),csrf: str = Form(),db: Session = Depends(get_db)):
    check_csrf(request, csrf)
    username, email = username.strip(), email.strip().lower()
    if len(username) < 3 or len(password) < 8 or "@" not in email:
        return templates.TemplateResponse(
            request=request,
            name="register.html",
            context={
                "csrf": csrf_token(request),
                "error": "Такий логін або email вже використовується."},status_code=400)
    existing = db.query(User).filter((User.username == username) | (User.email == email)).first()
    if existing:
        return templates.TemplateResponse(
            request=request,
            name="register.html",
            context={
                "csrf": csrf_token(request),
                "error": "Перевірте дані: логін від 3 символів, пароль від 8 символів, коректний email."},status_code=400)
    user = User(username=username, email=email, password_hash=hash_password(password),
        telegram_chat_id=telegram_chat_id.strip() or None)
    db.add(user)
    db.commit()
    db.refresh(user)
    request.session["user_id"] = user.id
    request.session["csrf_token"] = secrets.token_urlsafe(32)
    log_action(db, user.id, "Зареєструвався")
    return RedirectResponse("/dashboard", status_code=303)

@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"csrf": csrf_token(request),
            "error": None})

@app.post("/login")
def login(request: Request,username: str = Form(),password: str = Form(),csrf: str = Form(),db: Session = Depends(get_db)):
    check_csrf(request, csrf)
    user = db.query(User).filter(User.username == username.strip()).first()
    if not user or not verify_password(password, user.password_hash):
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={
                "csrf": csrf_token(request),
                "error": "Неправильний логін або пароль."},status_code=400)
    request.session.clear()
    request.session["user_id"] = user.id
    request.session["csrf_token"] = secrets.token_urlsafe(32)
    log_action(db, user.id, "Увійшов у систему")
    return RedirectResponse("/admin" if user.role == "admin" else "/dashboard", status_code=303)

@app.post("/logout")
def logout(request: Request, csrf: str = Form(...), db: Session = Depends(get_db)):
    check_csrf(request, csrf)
    user = current_user(request, db)
    if user:
        log_action(db, user.id, "Вийшов із системи")
    request.session.clear()
    return RedirectResponse("/", status_code=303)

@app.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    requests_list = db.query(RepairRequest).filter(
        RepairRequest.user_id == user.id).order_by(RepairRequest.created_at.desc()).all()
    return templates.TemplateResponse(request=request,
        name="dashboard.html",
        context={"user": user,"requests": requests_list,"csrf": csrf_token(request)})

@app.post("/requests/create")
async def create_request(request: Request,title: str = Form(),device_type: str = Form(),description: str = Form(),csrf: str = Form(),photo: UploadFile | None = File(None),db: Session = Depends(get_db)):
    user = require_user(request, db)
    check_csrf(request, csrf)
    title, device_type, description = title.strip(), device_type.strip(), description.strip()
    if not title or len(title) > 120 or not device_type or len(description) < 5:
        raise HTTPException(status_code=400, detail="Перевірте заповнення полів.")
    photo_path = None
    if photo and photo.filename:
        ext = Path(photo.filename).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            raise HTTPException(status_code=400, detail="Дозволені фото JPG, PNG або WEBP.")
        content = await photo.read()
        if len(content) > MAX_FILE_SIZE:
            raise HTTPException(status_code=400, detail="Фото має бути не більше 5 МБ.")
        safe_name = f"{secrets.token_hex(16)}{ext}"
        (UPLOAD_DIR / safe_name).write_bytes(content)
        photo_path = safe_name
    item = RepairRequest(title=title, device_type=device_type, description=description,photo_path=photo_path, user_id=user.id)
    db.add(item)
    db.commit()
    db.refresh(item)
    log_action(db, user.id, f"Створив заявку №{item.id}")
    return RedirectResponse("/dashboard", status_code=303)

@app.get("/admin", response_class=HTMLResponse)
def admin_page(request: Request,q: str = "",status: str = "",db: Session = Depends(get_db)):
    user = require_admin(request, db)
    query = db.query(RepairRequest).join(User)
    if q.strip():
        term = f"%{q.strip()}%"
        query = query.filter(
            (RepairRequest.title.ilike(term)) |
            (RepairRequest.device_type.ilike(term)) |
            (User.username.ilike(term)) |
            (User.email.ilike(term)))
    if status in STATUSES:
        query = query.filter(RepairRequest.status == status)
    items = query.order_by(RepairRequest.created_at.desc()).all()
    stats = {"total": db.query(RepairRequest).count(),
        "new": db.query(RepairRequest).filter(RepairRequest.status == "Нова").count(),"repair": db.query(RepairRequest).filter(RepairRequest.status == "У ремонті").count(),
        "done": db.query(RepairRequest).filter(RepairRequest.status == "Завершена").count()}
    return templates.TemplateResponse(
        request=request,
        name="admin.html",
        context={"user": user,"items": items,"stats": stats,"statuses": STATUSES,"selected_status": status,"q": q,"csrf": csrf_token(request)})

@app.post("/admin/request/{request_id}/update")
async def update_request(request: Request,request_id: int, status: str = Form(...),comment: str = Form(""),csrf: str = Form(...),db: Session = Depends(get_db)):
    admin = require_admin(request, db)
    check_csrf(request, csrf)
    if status not in STATUSES:
        raise HTTPException(status_code=400, detail="Невідомий статус.")
    item = db.get(RepairRequest, request_id)
    if not item:
        raise HTTPException(status_code=404, detail="Заявку не знайдено.")
    item.status = status
    item.admin_comment = comment.strip()[:2000] or None
    db.commit()
    log_action(db, admin.id, f"Оновив заявку №{item.id}: {status}")
    await manager.notify_user(item.user_id, {"request_id": item.id, "status": item.status})
    await send_telegram_message(item.owner.telegram_chat_id,f"Заявка №{item.id}: статус змінено на «{item.status}».")
    return RedirectResponse("/admin", status_code=303)

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    #дані до вебсокет
    user_id = websocket.scope.get("session", {}).get("user_id")
    if not user_id:
        await websocket.close(code=1008)
        return
    await manager.connect(websocket, int(user_id))
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket, int(user_id))



@app.get("/health")
def health():
    return {"status": "ok"}

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
