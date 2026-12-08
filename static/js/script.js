// Підключення до WebSocket. Повідомлення виводяться в консолі браузера.
// Сторінка автоматично перевіряє наявність підтримки WebSocket.
if (window.location.pathname === "/dashboard" && "WebSocket" in window) {
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const socket = new WebSocket(`${protocol}//${window.location.host}/ws`);
    socket.onmessage = (event) => {
        const data = JSON.parse(event.data);
        console.log("Оновлено заявку:", data);
        // Для простого проєкту повідомляємо клієнта, що статус оновився.
        alert(`Заявка №${data.request_id}: новий статус — ${data.status}`);
    };
}
