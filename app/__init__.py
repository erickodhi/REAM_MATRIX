import os
from flask import Flask, redirect, url_for, flash, request
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from flask_login import LoginManager, current_user
from sqlalchemy import inspect, text  # Added: Safely checks & updates existing SQLite tables without data loss
from .models import db, User, School
from .routes.hoi import hoi_bp
from app.routes.exam import exam_bp  # Correct: looks inside the app package

migrate = Migrate()
login_manager = LoginManager()

def create_app():
    app = Flask(__name__)
    
    # Configurations
    app.config['SECRET_KEY'] = 'your-super-secret-key-change-this'
    
    # Use Render's persistent disk (/var/data) in production; fall back to local SQLite on your laptop
    if os.path.exists('/var/data'):
        app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:////var/data/ream_matrix.db'
    else:
        app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///ream_matrix.db'
        
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    
    # Initialize extensions
    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    login_manager.login_view = 'auth.login'
    
    @login_manager.user_loader
    def load_user(user_id):
        return User.query.get(int(user_id))
        
    # Subscription Enforcement Middleware
    @app.before_request
    def check_school_status():
        if request.endpoint and ('static' in request.endpoint or 'auth' in request.endpoint or 'super_admin' in request.endpoint):
            return
        
        if current_user.is_authenticated and current_user.role != 'super_admin' and current_user.school_id:
            school = School.query.get(current_user.school_id)
            if school and not school.is_active:
                flash('Your school account has been suspended due to non-payment. Please contact the system administrator.', 'danger')
                return redirect(url_for('auth.suspended'))

    # Register Blueprints
    from .routes.auth import auth_bp
    from .routes.school_admin import school_admin_bp
    from .routes.super_admin import super_admin_bp
    from .routes.ream_collection import ream_collection_bp
    from .routes.library import library_bp  # Phase 1: Library & Book Handover Blueprint
    
    app.register_blueprint(auth_bp)
    app.register_blueprint(school_admin_bp)
    app.register_blueprint(super_admin_bp)
    app.register_blueprint(ream_collection_bp)
    app.register_blueprint(hoi_bp)
    app.register_blueprint(exam_bp, url_prefix='/exam')
    app.register_blueprint(library_bp)  # Phase 1: Registers /library routes

    # Ensure tables exist on the persistent disk, safely add academic_year if missing, and seed initial Super Admin
    with app.app_context():
        db.create_all()
        inspector = inspect(db.engine)
        existing_tables = inspector.get_table_names()

        if 'exam_requisitions' in existing_tables:
            cols = [c['name'] for c in inspector.get_columns('exam_requisitions')]
            if 'academic_year' not in cols:
                db.session.execute(text("ALTER TABLE exam_requisitions ADD COLUMN academic_year VARCHAR(20) NOT NULL DEFAULT '2026'"))
                db.session.commit()

        if 'store_collections' in existing_tables:
            cols = [c['name'] for c in inspector.get_columns('store_collections')]
            if 'academic_year' not in cols:
                db.session.execute(text("ALTER TABLE store_collections ADD COLUMN academic_year VARCHAR(20) NOT NULL DEFAULT '2026'"))
                db.session.commit()

        # Create initial Super Admin if none exists on the fresh disk
        if not User.query.filter_by(role='super_admin').first():
            admin = User(username='superadmin', role='super_admin')
            admin.set_password('Admin@2026')
            db.session.add(admin)
            db.session.commit()
    
    return app