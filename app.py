# -*- coding: utf-8 -*-
"""
سرور لایسنس - یک سرویس کوچک و مستقل که شما (فروشنده) روی یک هاست عمومی
(دارای آدرس اینترنتی) اجرا می‌کنید. نرم‌افزار حسابداری که به مشتری‌ها
می‌فروشید، هر از گاهی به این سرور وصل می‌شود و کد لایسنس مشتری را تایید
می‌کند.

اجرا (برای تست محلی):
    pip install -r requirements.txt
    python app.py
سپس روی http://localhost:6000/admin/login با رمز پیش‌فرض وارد شوید (به README.md مراجعه کنید).

برای انتشار واقعی، این پوشه را روی یک سرویس میزبانی (مثل یک VPS ساده،
Railway، Render، PythonAnywhere) قرار دهید تا یک آدرس اینترنتی دائمی
(https://...) داشته باشد.
"""
import os
import secrets
import string
from datetime import datetime, date

from flask import Flask, request, jsonify, render_template, redirect, url_for, session, flash
from flask_sqlalchemy import SQLAlchemy

BASE_DIR = os.path.abspath(os.path.dirname(__file__))

app = Flask(__name__)
app.config["SECRET_KEY"] = "change-this-secret-key"
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///" + os.path.join(BASE_DIR, "licenses.db")
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

# رمز ورود پنل مدیریت - قبل از انتشار واقعی حتما تغییر بدید
ADMIN_PASSWORD = os.environ.get("LICENSE_ADMIN_PASSWORD", "changeme123")

# لیست امکاناتی که می‌شود در یک کد لایسنس فعال کرد
AVAILABLE_FEATURES = [
    ("payroll", "ماژول حقوق و بیمه"),
    ("activity_log", "گزارش فعالیت کاربران"),
    ("letterhead_print", "سربرگ اختصاصی و چاپ رسمی"),
    ("multi_user", "امکان افزودن بیش از یک کاربر"),
]

db = SQLAlchemy(app)


class LicenseKey(db.Model):
    __tablename__ = "license_keys"
    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(32), unique=True, nullable=False)
    customer_name = db.Column(db.String(128))
    features = db.Column(db.String(255), default="")  # comma-separated feature codes
    expires_at = db.Column(db.Date, nullable=True)     # خالی = بدون انقضا
    max_activations = db.Column(db.Integer, default=1)
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def feature_list(self):
        return [f for f in (self.features or "").split(",") if f]

    def is_expired(self):
        return self.expires_at is not None and self.expires_at < date.today()


class Activation(db.Model):
    __tablename__ = "activations"
    id = db.Column(db.Integer, primary_key=True)
    license_key_id = db.Column(db.Integer, db.ForeignKey("license_keys.id"), nullable=False)
    machine_id = db.Column(db.String(128), nullable=False)
    first_seen = db.Column(db.DateTime, default=datetime.utcnow)
    last_seen = db.Column(db.DateTime, default=datetime.utcnow)

    license_key = db.relationship("LicenseKey", backref="activations")


def generate_key():
    alphabet = string.ascii_uppercase + string.digits
    parts = ["".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(4)]
    return "-".join(parts)


# ---------------------------------------------------------------------------
# API - این بخش را نرم‌افزار حسابداری مشتری صدا می‌زند
# ---------------------------------------------------------------------------

@app.route("/api/verify", methods=["POST"])
def api_verify():
    data = request.get_json(silent=True) or {}
    key_str = (data.get("license_key") or "").strip().upper()
    machine_id = (data.get("machine_id") or "").strip()

    lk = LicenseKey.query.filter_by(key=key_str).first()

    if not lk:
        return jsonify({"valid": False, "features": [], "message": "کد لایسنس یافت نشد."})
    if not lk.is_active:
        return jsonify({"valid": False, "features": [], "message": "این لایسنس غیرفعال شده است."})
    if lk.is_expired():
        return jsonify({"valid": False, "features": [], "message": "اعتبار این لایسنس به پایان رسیده است."})

    activation = Activation.query.filter_by(license_key_id=lk.id, machine_id=machine_id).first()
    if not activation:
        active_count = Activation.query.filter_by(license_key_id=lk.id).count()
        if active_count >= lk.max_activations:
            return jsonify({
                "valid": False, "features": [],
                "message": "این لایسنس روی حداکثر تعداد سیستم مجاز فعال شده است.",
            })
        activation = Activation(license_key_id=lk.id, machine_id=machine_id)
        db.session.add(activation)
    else:
        activation.last_seen = datetime.utcnow()

    db.session.commit()

    return jsonify({
        "valid": True,
        "features": lk.feature_list(),
        "expires_at": lk.expires_at.isoformat() if lk.expires_at else None,
        "customer_name": lk.customer_name,
        "message": "لایسنس معتبر است.",
    })


# ---------------------------------------------------------------------------
# پنل مدیریت (ساده) برای صدور و مدیریت کدهای لایسنس
# ---------------------------------------------------------------------------

def admin_required(f):
    from functools import wraps

    @wraps(f)
    def wrapped(*args, **kwargs):
        if not session.get("is_admin"):
            return redirect(url_for("admin_login"))
        return f(*args, **kwargs)
    return wrapped


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        if request.form.get("password") == ADMIN_PASSWORD:
            session["is_admin"] = True
            return redirect(url_for("admin_keys"))
        flash("رمز عبور اشتباه است.", "danger")
    return render_template("login.html")


@app.route("/admin/logout")
def admin_logout():
    session.pop("is_admin", None)
    return redirect(url_for("admin_login"))


@app.route("/admin/keys")
@admin_required
def admin_keys():
    keys = LicenseKey.query.order_by(LicenseKey.created_at.desc()).all()
    return render_template("keys.html", keys=keys, available_features=AVAILABLE_FEATURES)


@app.route("/admin/keys/new", methods=["POST"])
@admin_required
def admin_key_new():
    customer_name = request.form.get("customer_name", "").strip()
    features = request.form.getlist("features")
    expires_at_str = request.form.get("expires_at")
    max_activations = int(request.form.get("max_activations") or 1)

    key = LicenseKey(
        key=generate_key(),
        customer_name=customer_name,
        features=",".join(features),
        expires_at=datetime.strptime(expires_at_str, "%Y-%m-%d").date() if expires_at_str else None,
        max_activations=max_activations,
    )
    db.session.add(key)
    db.session.commit()
    flash(f"کد لایسنس جدید صادر شد: {key.key}", "success")
    return redirect(url_for("admin_keys"))


@app.route("/admin/keys/<int:key_id>/toggle", methods=["POST"])
@admin_required
def admin_key_toggle(key_id):
    lk = LicenseKey.query.get_or_404(key_id)
    lk.is_active = not lk.is_active
    db.session.commit()
    flash("وضعیت لایسنس تغییر کرد.", "info")
    return redirect(url_for("admin_keys"))


@app.route("/admin/keys/<int:key_id>/delete", methods=["POST"])
@admin_required
def admin_key_delete(key_id):
    lk = LicenseKey.query.get_or_404(key_id)
    Activation.query.filter_by(license_key_id=lk.id).delete()
    db.session.delete(lk)
    db.session.commit()
    flash("کد لایسنس حذف شد.", "info")
    return redirect(url_for("admin_keys"))


@app.route("/")
def index():
    return redirect(url_for("admin_login"))


if __name__ == "__main__":
    with app.app_context():
        db.create_all()
    app.run(host="0.0.0.0", port=6000, debug=False)
