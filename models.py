#models.py
from datetime import datetime
from flask_login import UserMixin
from sqlalchemy import func
from sqlalchemy.orm import relationship
from werkzeug.security import generate_password_hash, check_password_hash
from __init__ import db, login_manager


# ============================================================
# User Model (Authentication & Roles)
# ============================================================
class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), unique=True, nullable=False)
    password_hash = db.Column(db.Text, nullable=False)
    role = db.Column(db.String(20), nullable=False)  # "superuser" or "accountant"
    approved_transactions = db.relationship("Transaction", backref="approved_user", lazy=True)

    # ---------------- Methods ----------------
    def set_password(self, password: str):
        """Hash and store password securely."""
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        """Verify entered password against stored hash."""
        return check_password_hash(self.password_hash, password)


@login_manager.user_loader
def load_user(user_id):
    """Flask-Login: load user by ID."""
    return User.query.get(int(user_id))


# ============================================================
# Student Model
# ============================================================
class Student(db.Model):
    __tablename__ = "students"

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.String(100), unique=True, nullable=False)
    student_name = db.Column(db.String(100), nullable=False)
    batch = db.Column(db.String(10), nullable=False)  # e.g., "2023"
    department = db.Column(db.String(50), nullable=False)
    hostel_status = db.Column(db.String(20), nullable=False)  # hostel/day scholar
    admission_type = db.Column(db.String(20), nullable=False)  # regular/lateral
    quota = db.Column(db.String(20), nullable=False)  # management/counseling
    scholarship = db.Column(db.String(50), nullable=True)  # optional
    transport_info = db.Column(db.String(100), nullable=True)  # stores route-stop for day scholars
    course_duration = db.Column(db.Integer, nullable=False)
    is_active = db.Column(db.Boolean, default=True)
    dropped_year = db.Column(db.Integer, nullable=True)
    dropped_sem = db.Column(db.Integer, nullable=True)

    # ---------------- Relationships ----------------
    fee_records = db.relationship("FeeRecord", backref="student", lazy="dynamic")

    # ---------------- Computed Properties ----------------
    @property
    def total_fee(self):
        result = db.session.query(func.sum(FeeRecord.total_fee)).filter(FeeRecord.student_id == self.id).scalar()
        return result or 0.0

    @property
    def paid_amount(self):
        result = db.session.query(func.sum(Transaction.amount)) \
            .join(FeeRecord, FeeRecord.id == Transaction.fee_record_id) \
            .filter(FeeRecord.student_id == self.id) \
            .scalar()
        return result or 0.0

    @property
    def due_amount(self):
        return self.total_fee - self.paid_amount


# ============================================================
# Fee Policy Models
# ============================================================
class FeePolicy(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    batch = db.Column(db.Integer, nullable=False)
    department = db.Column(db.String(100), nullable=False)
    academic_year = db.Column(db.Integer, nullable=False)
    tuition_fee = db.Column(db.Float, nullable=False)
    hostel_fee = db.Column(db.Float, default=0)
    scholarship_adjustment = db.Column(db.Float, default=0)

    created_at = db.Column(db.DateTime, default=datetime.now)
    updated_at = db.Column(
        db.DateTime,
        default=datetime.now,
        onupdate=datetime.now
    )
    transport_routes = relationship("TransportRoute", backref="policy", lazy=True, cascade="all, delete-orphan")


class TransportRoute(db.Model):
    __tablename__ = "transport_routes"
    id = db.Column(db.Integer, primary_key=True)
    policy_id = db.Column(db.Integer, db.ForeignKey('fee_policy.id'), nullable=False)
    route_name = db.Column(db.String(100), nullable=False)
    stop = db.Column(db.String(100), nullable=True)
    fee = db.Column(db.Float, nullable=False)


# ============================================================
# Fee Record Model (Per Year Fees)
# ============================================================
class FeeRecord(db.Model):
    __tablename__ = "fee_records"

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False)
    academic_year = db.Column(db.Integer, nullable=False)  # year of study
    total_fee = db.Column(db.Float, nullable=False)
    amount_paid = db.Column(db.Float, nullable=False, default=0.0)
    due_amount = db.Column(db.Float, nullable=False)
    overpayment = db.Column(db.Float, nullable=False, default=0.0)
    last_updated = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)
    fee_breakdown = db.Column(db.Text, nullable=True) # JSON dump of fee components

    # ---------------- Relationships ----------------
    transactions = relationship("Transaction", backref="fee_record", lazy=True, cascade="all, delete-orphan")


# ============================================================
# Transaction Model (Payment Entries)
# ============================================================
class Transaction(db.Model):
    __tablename__ = "transactions"

    id = db.Column(db.Integer, primary_key=True)
    fee_record_id = db.Column(db.Integer, db.ForeignKey("fee_records.id"), nullable=False)
    receipt_no = db.Column(db.String(50), nullable=False)
    payment_date = db.Column(db.DateTime, default=datetime.now)
    amount = db.Column(db.Float, nullable=False)
    payment_method = db.Column(db.String(50), nullable=True)
    fee_type = db.Column(db.String(50))    

    transaction_id = db.Column(db.String(100), nullable=True)  # for digital/wired payments
    bank_name = db.Column(db.String(100), nullable=True)
    remarks = db.Column(db.String(200), nullable=True)

    status = db.Column(db.String(20), default="pending") # pending, approved, rejected

    approved_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    approved_at = db.Column(db.DateTime, nullable=True)

# ============================================================
# Default Users Seeder
# ============================================================
def create_default_users():
    """Create default superuser and accountant if they don't exist."""
    from sqlalchemy.exc import IntegrityError

    defaults = [
        {"username": "admin", "password": "admin123", "role": "superuser"},
        {"username": "accounts", "password": "accounts123", "role": "accountant"},
    ]

    for entry in defaults:
        user = User.query.filter_by(username=entry["username"]).first()
        if not user:
            user = User(username=entry["username"], role=entry["role"])
            user.set_password(entry["password"])
            db.session.add(user)
            try:
                db.session.commit()
                print(f"[INFO] Created default user: {entry['username']} ({entry['role']})")
            except IntegrityError:
                db.session.rollback()
                print(f"[WARN] Could not create {entry['username']} (already exists).")