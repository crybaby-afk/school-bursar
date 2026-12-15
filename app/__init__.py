import os
import click
from datetime import timedelta
from flask import Flask, jsonify, send_from_directory
from werkzeug.security import generate_password_hash
from .models import db, seed_core, User


def create_app(config=None):
    app = Flask(__name__, static_folder="static")
    env = os.environ.get("APP_ENV", "development")
    key = os.environ.get("SECRET_KEY")
    if not key:
        if env == "production":
            raise RuntimeError("SECRET_KEY must be set in production")
        key = "dev-only-insecure-key"
    uri = os.environ.get("DATABASE_URL", "sqlite:///dev.db")
    if uri.startswith("postgres://"):
        uri = uri.replace("postgres://", "postgresql://", 1)
    app.config.update(
        SECRET_KEY=key, SQLALCHEMY_DATABASE_URI=uri, SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=(env == "production"),
        PERMANENT_SESSION_LIFETIME=timedelta(minutes=30), MAX_CONTENT_LENGTH=1 << 20)
    if config:
        app.config.update(config)
    db.init_app(app)

    from .routes import bp
    app.register_blueprint(bp)

    @app.get("/")
    def index():
        return send_from_directory(app.static_folder, "index.html")

    @app.after_request
    def headers(r):
        r.headers["X-Content-Type-Options"] = "nosniff"
        r.headers["X-Frame-Options"] = "DENY"
        r.headers["Referrer-Policy"] = "no-referrer"
        r.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"
        if env == "production":
            r.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if r.mimetype == "application/json":
            r.headers["Cache-Control"] = "no-store"
        return r

    for code in (404, 405, 413):
        app.register_error_handler(code, lambda e: (jsonify(error=e.name), e.code))

    @app.errorhandler(Exception)
    def boom(e):  # never leak internals
        from werkzeug.exceptions import HTTPException
        if isinstance(e, HTTPException):
            return jsonify(error=e.name), e.code
        db.session.rollback()
        app.logger.exception("unhandled")
        return jsonify(error="Internal error"), 500

    @app.cli.command("init-db")
    def init_db():
        db.create_all(); seed_core(); click.echo("Database ready.")

    @app.cli.command("create-admin")
    @click.argument("username")
    @click.password_option()
    def create_admin(username, password):
        from .routes import check_password_policy
        check_password_policy(password)
        db.session.add(User(username=username.lower(), password_hash=generate_password_hash(password), role="admin"))
        db.session.commit(); click.echo("Admin created.")
    return app
