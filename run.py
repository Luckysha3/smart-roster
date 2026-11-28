import os

from app import create_app

app = create_app()

if __name__ == "__main__":
    is_dev = os.getenv("FLASK_ENV", "production") == "development"
    app.run(debug=is_dev, host="127.0.0.1", port=int(os.getenv("PORT", "5000")))
