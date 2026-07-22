# PhoenixDF Frontend

Next.js tabanlı arayüz, Flask uygulamasının `/api/v1` REST katmanını kullanır. Mevcut Jinja ekranları kaldırılmamıştır.

## Geliştirme

1. Kökte Flask'ı çalıştırın: `.venv\\Scripts\\python.exe app.py`
2. `frontend/.env.example` dosyasını `.env.local` olarak kopyalayın.
3. `npm install` ve `npm run dev` komutlarını `frontend` içinde çalıştırın.

Next.js, `/api/v1` isteklerini `FLASK_API_ORIGIN` adresine yönlendirir; böylece oturum çerezi aynı origin üzerinden güvenle taşınır.
