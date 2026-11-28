from flask import Flask
from sqlalchemy.exc import IntegrityError

from app.config import Config
from app.extensions import db


def create_app(config_object: type[Config] | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_object(config_object or Config)

    db.init_app(app)

    from app.routes import bp as main_bp

    app.register_blueprint(main_bp)

    with app.app_context():
        from app import models  # noqa: F401
        from seed import seed_database

        db.create_all()
        if app.config.get("AUTO_SEED", True) and models.Pod.query.first() is None:
            try:
                seed_database(reset=False)
            except IntegrityError:
                # Safe guard if concurrent workers race on initial startup
                db.session.rollback()

    return app
