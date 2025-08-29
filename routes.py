# routes.py
from flask import Blueprint, render_template, redirect, url_for, request, flash, send_file, abort, jsonify
from flask_login import login_user, logout_user, login_required, current_user
from io import BytesIO
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
from models import User, Student, FeeRecord, Transaction, FeePolicy, TransportRoute, create_default_users
from utils import (
    apply_fee_policy, record_payment, get_fee_breakdown, update_fee_record_with_transaction
)
from __init__ import db
from datetime import datetime
from flask_wtf.csrf import generate_csrf
import json
import ast
import os
routes = Blueprint('routes', __name__)


# ------------------ DEFAULT USERS ------------------ #
@routes.before_app_request
def ensure_default_users():
    """Ensure default users exist on app start."""
    create_default_users()


# ------------------ AUTH ------------------ #
@routes.route('/', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return _redirect_by_role(current_user.role)

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '').strip()

        user = User.query.filter_by(username=username).first()
        if user and user.check_password(password):
            login_user(user)
            return _redirect_by_role(user.role)
        flash("Invalid username or password.", "error")

    return render_template('login.html')


@routes.route('/logout', methods=['POST'])
@login_required
def logout():
    logout_user()
    flash("Logged out successfully", "success")
    return redirect(url_for('routes.login'))


def _redirect_by_role(role: str):
    """Redirect based on role to the dashboard where cards/actions are shown."""
    if role in ["admin", "superuser", "accountant"]:
        return redirect(url_for('routes.dashboard'))
    else:
        flash("Unknown role assigned. Contact admin.", "error")
        logout_user()
        return redirect(url_for('routes.login'))

# ------------------ DASHBOARD ------------------ #
@routes.route('/dashboard')
@login_required
def dashboard():
    role = current_user.role.lower().strip()

    if role == "accountant":
        actions = [
            {"title": "Student Management", "url": url_for("routes.view_students")},
            {"title": "Fees Info", "url": url_for("routes.fee_info")},
            {"title": "Due List", "url": url_for("routes.due_list")},
        ]
    elif role in ["admin", "superuser"]:
        actions = [
            {"title": "Approve Transactions", "url": url_for("routes.approve_transactions")},
            {"title": "Fee Policy", "url": url_for("routes.fee_policy")},
        ]
    else:
        actions = []

    return render_template("dashboard.html", actions=actions)


# ------------------ STUDENTS ------------------ #
@routes.route('/students/add', methods=['GET', 'POST'])
@login_required
def student_management():
    if current_user.role != "accountant":
        abort(403)

    if request.method == 'POST':
        student_id = request.form['student_id'].strip()

        # 🔹 1. Check if student_id already exists
        existing = Student.query.filter_by(student_id=student_id).first()
        if existing:
            flash("Student ID already exists!", "error")
            return render_template("student_management.html")

        department = request.form['department'].strip()
        if department == "Other":
            department = request.form.get("other_department", "").strip()

        hostel_status = request.form['hostel_status'].strip()
        transport_info = None
        if hostel_status == "day_scholar":
            transport_info = request.form.get("boarding_point", "").strip()

        new_student = Student(
            student_id=student_id,
            student_name=request.form['student_name'].strip(),
            batch=request.form['batch'].strip(),
            department=department,
            hostel_status=hostel_status,
            admission_type=request.form['admission_type'].strip(),
            quota=request.form['quota'].strip(),
            scholarship=request.form.get('scholarship', '').strip() or None,
            transport_info=transport_info,
            course_duration=int(request.form['course_duration'])
        )

        db.session.add(new_student)
        db.session.commit()
        flash("Student added successfully!", "success")

        return render_template("student_management.html")

    return render_template('student_management.html')


@routes.route('/students')
@login_required
def view_students():
    if current_user.role != "accountant":
        abort(403)

    batch = request.args.get('batch')
    department = request.args.get('department')
    hostel_status = request.args.get('hostel_status')
    status = request.args.get('status')

    query = Student.query
    if batch:
        query = query.filter_by(batch=batch)
    if department:
        query = query.filter_by(department=department)
    if hostel_status:
        query = query.filter_by(hostel_status=hostel_status)
    if status:
        if status == "active":
            query = query.filter_by(is_active=True)
        elif status == "inactive":
            query = query.filter_by(is_active=False)

    students = query.all()

    batches = [b[0] for b in db.session.query(Student.batch).distinct()]
    departments = [d[0] for d in db.session.query(Student.department).distinct()]

    return render_template(
        'view_students.html',
        students=students,
        batches=batches,
        departments=departments
    )


# ------------------ EDIT STUDENTS ------------------ #
@routes.route('/students/edit', methods=['POST'])
@login_required
def edit_student():
    if current_user.role != "accountant":
        abort(403)

    student = Student.query.get_or_404(request.form['id'])
    student.student_name = request.form['student_name'].strip()
    student.batch = request.form['batch'].strip()
    student.department = request.form['department'].strip()
    student.scholarship = request.form.get('scholarship', '').strip() or None

    # Track previous hostel_status
    prev_hostel_status = student.hostel_status
    new_hostel_status = request.form['hostel_status']
    student.hostel_status = new_hostel_status

    status = request.form['status']
    if status == "inactive":
        student.is_active = False
        student.dropped_year = request.form.get('dropped_year', None)
        student.dropped_sem = request.form.get('dropped_sem', None)
    else:
        student.is_active = True
        student.dropped_year = None
        student.dropped_sem = None

    db.session.commit()

    # Update future FeeRecords if hostel_status changed
    if prev_hostel_status != new_hostel_status:
        from utils import get_fee_breakdown
        import json
        current_year = datetime.now().year
        future_records = student.fee_records.filter(FeeRecord.academic_year >= current_year).all()
        for record in future_records:
            breakdown_data = get_fee_breakdown(student.id, record.academic_year)
            record.total_fee = breakdown_data["total_fee"]
            record.due_amount = breakdown_data["total_fee"] - record.amount_paid
            record.fee_breakdown = json.dumps(breakdown_data["breakdown"])
        db.session.commit()

    flash("Student updated successfully!", "success")
    return redirect(url_for('routes.view_students'))


# ------------------ FEES ------------------ #
@routes.route('/fee_info')
@login_required
def fee_info():
    if current_user.role != "accountant":
        abort(403)

    batches = [b[0] for b in db.session.query(Student.batch).distinct().order_by(Student.batch)]
    departments = [d[0] for d in db.session.query(Student.department).distinct().order_by(Student.department)]

    batch = request.args.get('batch')
    department = request.args.get('department')
    status = request.args.get('status')

    filters_applied = request.args.get('apply') is not None

    query = Student.query
    if batch:
        query = query.filter_by(batch=batch)
    if department:
        query = query.filter_by(department=department)
    if status == 'inactive':
        query = query.filter_by(is_active=False)
    else:
        query = query.filter_by(is_active=True)

    students = query.all() if filters_applied else []

    return render_template(
        'fee_info.html',
        students=students,
        selected_batch=batch,
        selected_department=department,
        filters_applied=filters_applied,
        batches=batches,
        departments=departments
    )


@routes.route('/fee_info/<int:student_id>', methods=['GET', 'POST'])
@login_required
def student_fee_details(student_id):
    if current_user.role != "accountant":
        abort(403)

    student = Student.query.get_or_404(student_id)
    fee_records = FeeRecord.query.filter_by(student_id=student_id).order_by(FeeRecord.academic_year).all()

    # Apply the fee policy if no fee records exist for the student
    if not fee_records:
        apply_fee_policy(student.id, 1)  # Assuming a starting academic year of 1
        fee_records = FeeRecord.query.filter_by(student_id=student_id).order_by(FeeRecord.academic_year).all()

    records_with_breakdown = []
    for r in fee_records:
        breakdown = json.loads(r.fee_breakdown or "[]")

        tuition_fee = next((f["amount"] for f in breakdown if "Tuition" in f["name"]), 0)
        hostel_fee = next((f["amount"] for f in breakdown if "Hostel" in f["name"]), 0)
        transport_entry = next((f for f in breakdown if "Transport" in f["name"]), None)
        transport_fee = transport_entry["amount"] if transport_entry else 0
        transport_label = transport_entry["name"] if transport_entry else None

        # Logic for displaying columns
        # Tuition fee always shown
        # Hostel fee only if hostel_status == 'hostel', else None
        # Transport fee only if hostel_status == 'day_scholar', else None
        # Both hostel and transport fee are None if 'self_commute'
        show_hostel_fee = student.hostel_status == "hostel"
        show_transport_fee = student.hostel_status == "day_scholar"
        if student.hostel_status == "self_commute":
            hostel_fee_display = None
            transport_fee_display = None
        else:
            hostel_fee_display = hostel_fee if show_hostel_fee and hostel_fee > 0 else None
            transport_fee_display = transport_fee if show_transport_fee and transport_fee > 0 else None

        total_fee = r.total_fee or 0
        amount_paid = r.amount_paid or 0
        safe_paid = min(amount_paid, total_fee)
        due_amount = max(total_fee - amount_paid, 0)
        overpayment = max(amount_paid - total_fee, 0)

        records_with_breakdown.append({
            "academic_year": r.academic_year,
            "total_fee": total_fee,
            "tuition_fee": tuition_fee,
            "hostel_fee": hostel_fee_display,
            "transport_fee": transport_fee_display,
            "transport_label": transport_label,
            "safe_paid": safe_paid,
            "due_amount": due_amount,
            "overpayment": overpayment
        })

    # Collect transactions by academic year
    transactions_by_year = {
        r.academic_year: Transaction.query.filter_by(fee_record_id=r.id)
            .order_by(Transaction.payment_date).all()
        for r in fee_records
    }

    return render_template(
        'student_fee_details.html',
        student=student,
        records=records_with_breakdown,
        transactions_by_year=transactions_by_year,
        csrf_token=generate_csrf()
    )

@routes.route('/fee_entry/<int:student_id>/<int:year>', methods=['GET', 'POST'])
@login_required
def fee_entry(student_id, year):
    if current_user.role != "accountant":
        abort(403)

    student = Student.query.get_or_404(student_id)
    record = FeeRecord.query.filter_by(student_id=student.id, academic_year=year).first()

    if not record:
        record = apply_fee_policy(student.id, year)

    try:
        breakdown = get_fee_breakdown(student.id, year)
        fee_components = breakdown["breakdown"]
        total_fee = breakdown["total_fee"]
    except ValueError as e:
        flash(str(e), "error")
        return redirect(url_for('routes.student_fee_details', student_id=student.id))

    fee_types = ["Tuition", "Hostel", "Transport", "Other"]

    if request.method == 'POST':
        amount = float(request.form['amount'])
        receipt_no = request.form.get('receipt_no', '').strip()
        fee_type = request.form['fee_type']
        payment_method = request.form.get('payment_method', '').strip()
        remarks = request.form.get('remarks', '')
        transaction_id = request.form.get('transaction_id', '').strip()
        bank_name = request.form.get('bank_name', '').strip()
        payment_date = request.form.get('payment_date')

        # 1️⃣ Record the transaction
        transaction = record_payment( 
            record.id,
            amount,
            fee_type,
            remarks,
            receipt_no,
            payment_method=payment_method,
            transaction_id=transaction_id,
            bank_name=bank_name,
            payment_date=payment_date
        )
        db.session.commit()

        # 2️⃣ Immediately update fee record (paid/due/overpayment)
        update_fee_record_with_transaction(record, amount)
        db.session.commit()

        # 3️⃣ Redirect based on action
        action = request.form.get("action")
        if action == "save":
            flash("Payment recorded successfully!", "success")
            return redirect(url_for('routes.student_fee_details', student_id=student.id))
        elif action == "print":
            flash("Payment recorded and printing receipt...", "success")
            return redirect(url_for('routes.download_receipt', transaction_id=transaction.id))
        else:
            return redirect(url_for('routes.student_fee_details', student_id=student.id))

    return render_template(
        'fee_entry.html',
        student=student,
        record=record,
        year=year,
        fee_types=fee_types,
        fee_components=fee_components,
        total_fee=total_fee
    )


@routes.route('/fees/history/<int:record_id>')
@login_required
def fee_history(record_id):
    if current_user.role != "accountant":
        abort(403)

    record = FeeRecord.query.get_or_404(record_id)
    transactions = Transaction.query.filter_by(fee_record_id=record.id).all()
    return render_template('fee_history.html', record=record, transactions=transactions)


# ------------------ RECEIPT PDF ------------------ #
@routes.route('/receipt/<int:transaction_id>')
@login_required
def download_receipt(transaction_id):
    if current_user.role != "accountant":
        abort(403)

    transaction = Transaction.query.get_or_404(transaction_id)
    student = transaction.fee_record.student

    buffer = BytesIO()
    width, height = letter
    p = canvas.Canvas(buffer, pagesize=letter)

    logo_path = os.path.join(os.path.dirname(__file__), 'static/logo.png')
    if not os.path.exists(logo_path):
        logo_path = os.path.join(os.path.dirname(__file__), '../static/logo.png')

    # Logo (smaller, top-left)
    if os.path.exists(logo_path):
        p.drawImage(
            logo_path,
            40, height - 100,     # x=40 (margin left), y=height-120 (near top)
            width=90, height=90,  # smaller size
            mask='auto'
        )

    # College Name (aligned center, below logo space)
    p.setFont("Times-Bold", 28)
    p.drawCentredString(width / 2.0, height - 60, "Madha Engineering College")

    # Title
    p.setFont("Times-Bold", 22)
    p.drawCentredString(width / 2.0, height - 95, "Fee Receipt")


    details = [
        ("Date", transaction.payment_date.strftime('%d-%m-%Y %H:%M') if transaction.payment_date else "-"),
        ("Student ID", student.student_id),
        ("Name", student.student_name),
        ("Batch", student.batch),
        ("Department", student.department),
        ("Academic Year", transaction.fee_record.academic_year),
        ("Receipt No", getattr(transaction, 'receipt_no', '-') or '-'),
        ("Amount Remitted", f"Rs.{transaction.amount:,.2f}"),
        ("Transaction ID", transaction.transaction_id or "-"),
        ("Bank Name", transaction.bank_name or "-"),
        ("Payment Mode", transaction.payment_method or "-"),
        ("Fee Designation", transaction.fee_type or "-"),
        ("Remarks", transaction.remarks or "-")
    ]
    y = height - 160
    for label, value in details:
        if label in ["Receipt No", "Amount Remitted"]:
            font_size = 22
        else:
            font_size = 18
        p.setFont("Times-Bold", font_size)
        p.drawString(60, y, f"{label}:")
        p.setFont("Times-Roman", font_size)
        p.drawString(280, y, str(value))
        y -= (font_size + 10)

    # --- Signature Section ---
    sig_y = 100  # moved lower for breathing space
    p.setFont("Times-Roman", 18)
    p.drawString(60, sig_y, "Cashier")
    p.drawCentredString(width / 2.0, sig_y, "Accountant")
    p.drawRightString(width - 60, sig_y, "Student")

    # Signature lines
    p.setLineWidth(1.5)
    p.line(60, sig_y - 15, 200, sig_y - 15)             # Cashier
    p.line(width/2 - 80, sig_y - 15, width/2 + 80, sig_y - 15)  # Accountant
    p.line(width - 200, sig_y - 15, width - 60, sig_y - 15)  

    p.save()
    buffer.seek(0)
    receipt_no = getattr(transaction, 'receipt_no', None)
    filename = f"receipt_{receipt_no or transaction.id}.pdf"
    return send_file(
        buffer,
        as_attachment=True,
        download_name=filename,
        mimetype="application/pdf"
    )


# ------------------ FEE POLICY ------------------ #
@routes.route('/policy', methods=['GET', 'POST'])
@login_required
def fee_policy():
    if current_user.role.lower().strip() not in ["admin", "superuser"]:
        abort(403)

    if request.method == 'POST':
        # Create a new policy
        policy = FeePolicy(
            batch=request.form['batch'].strip(),
            department=request.form['department'].strip(),
            academic_year=int(request.form['academic_year']),
            tuition_fee=float(request.form['tuition_fee']),
            hostel_fee=float(request.form.get('hostel_fee', 0) or 0),
            scholarship_adjustment=float(request.form.get('scholarship_adjustment', 0) or 0)
        )
        db.session.add(policy)
        db.session.commit()

        # Handle multiple transport routes
        routes_data = {}
        for key, value in request.form.items(multi=True):
            if key.startswith('routes['):
                parts = key.split('[')
                idx = parts[1].split(']')[0]
                field = parts[2].split(']')[0]
                if idx not in routes_data:
                    routes_data[idx] = {}
                routes_data[idx][field] = value
        
        for route_id, route_data in routes_data.items():
            if route_data.get('name') and route_data.get('fee'):
                new_route = TransportRoute(
                    policy_id=policy.id,
                    route_name=route_data['name'],
                    stop=route_data.get('stop', ''),
                    fee=float(route_data['fee'])
                )
                db.session.add(new_route)

        db.session.commit()
        flash("Fee policy saved successfully!", "success")

    policies = FeePolicy.query.all()
    
    # Fetch transport routes for each policy
    policies_with_routes = []
    for policy in policies:
        routes = TransportRoute.query.filter_by(policy_id=policy.id).all()
        policies_with_routes.append({
            'policy': policy,
            'routes': routes
        })

    return render_template('fee_policy.html', policies_with_routes=policies_with_routes)


@routes.route('/policy/edit/<int:policy_id>', methods=['POST'])
@login_required
def edit_fee_policy(policy_id):
    if current_user.role.lower().strip() not in ["admin", "superuser"]:
        abort(403)

    policy = FeePolicy.query.get_or_404(policy_id)
    policy.batch = request.form['batch'].strip()
    policy.department = request.form['department'].strip()
    policy.academic_year = int(request.form['academic_year'])
    policy.tuition_fee = float(request.form['tuition_fee'])
    policy.hostel_fee = float(request.form.get('hostel_fee', 0) or 0)
    policy.scholarship_adjustment = float(request.form.get('scholarship_adjustment', 0) or 0)

    # Note: This AJAX call from the front end doesn't handle transport routes.
    # A full fix requires updating the JavaScript in fee_policy.html as well.
    # For now, the backend will update what it receives.

    db.session.commit()
    return jsonify({"success": True, "updated_at": policy.updated_at.strftime("%d-%m-%Y %H:%M:%S")})


@routes.route('/policy/delete/<int:policy_id>', methods=['POST'])
@login_required
def delete_fee_policy(policy_id):
    if current_user.role.lower().strip() not in ["admin", "superuser"]:
        abort(403)

    policy = FeePolicy.query.get_or_404(policy_id)
    db.session.delete(policy)
    db.session.commit()
    return jsonify({"success": True})


# ------------------ DUES ------------------ #
@routes.route('/dues')
@login_required
def due_list():
    if current_user.role != "accountant":
        abort(403)

    batch = request.args.get("batch")
    department = request.args.get("department")
    academic_year = request.args.get("academic_year")

    # 🔹 Dynamic filter values
    batches = [b[0] for b in db.session.query(Student.batch).distinct().all()]
    departments = [d[0] for d in db.session.query(Student.department).distinct().all()]
    academic_years = [y[0] for y in db.session.query(FeeRecord.academic_year).distinct().all()]

    # 🔹 Base query: join students and fee records
    query = (
        db.session.query(
            Student.student_id,
            Student.student_name.label("name"),
            Student.batch,
            Student.department,
            FeeRecord.academic_year,
            FeeRecord.due_amount
        )
        .join(FeeRecord, FeeRecord.student_id == Student.id)
        .filter(FeeRecord.due_amount > 0)  # only show students with dues
    )

    # 🔹 Apply filters
    if batch:
        query = query.filter(Student.batch == batch)
    if department:
        query = query.filter(Student.department == department)
    if academic_year:
        query = query.filter(FeeRecord.academic_year == academic_year)

    due_list = query.all()

    return render_template(
        "due_list.html",
        due_list=due_list,
        batches=batches,
        departments=departments,
        academic_years=academic_years
    )


# ------------------ APPROVE TRANSACTIONS ------------------ #
@routes.route('/approve_transactions', methods=['GET', 'POST'])
@login_required
def approve_transactions():
    if current_user.role.lower().strip() not in ["admin", "superuser"]:
        abort(403)

    if request.method == "POST":
        transaction_id = int(request.form.get("transaction_id"))
        action = request.form.get("action")

        transaction = Transaction.query.get_or_404(transaction_id)
        fee_record = transaction.fee_record

        if action == "approve":
            transaction.status = "approved"
            transaction.approved_by = current_user.id
            transaction.approved_at = datetime.now()
            
            # Apply payment and handle overpayment logic
            update_fee_record_with_transaction(fee_record, transaction.amount)

            flash(f"Transaction {transaction.id} approved.", "success")

        elif action == "reject":
            transaction.status = "rejected"
            transaction.approved_by = current_user.id
            transaction.approved_at = datetime.now()

            flash(f"Transaction {transaction.id} rejected.", "warning")

        db.session.commit()
        return redirect(url_for("routes.approve_transactions"))

    pending_transactions = Transaction.query.filter_by(status="pending").all()
    return render_template("approve_transactions.html", transactions=pending_transactions)


@routes.route('/toggle_student_status/<int:student_id>', methods=['POST'])
@login_required
def toggle_student_status(student_id):
    if current_user.role not in ['admin', 'accountant', 'superuser']:
        return jsonify({'success': False, 'error': 'Unauthorized'}), 403

    student = Student.query.get_or_404(student_id)
    data = request.get_json()
    if not data or 'status' not in data:
        return jsonify({'success': False, 'error': 'Missing status'}), 400

    new_status = data['status']
    if new_status not in ['active', 'inactive']:
        return jsonify({'success': False, 'error': 'Invalid status'}), 400

    if new_status == 'inactive':
        student.is_active = False
    else:
        student.is_active = True

    db.session.commit()
    return jsonify({'success': True, 'status': new_status})


@routes.route('/transactions_record')
@login_required
def transactions_record():
    if current_user.role not in ['accountant', 'admin', 'superuser']:
        abort(403)

    transactions = Transaction.query.join(Transaction.fee_record).join(FeeRecord.student).order_by(Transaction.payment_date.desc()).all()
    return render_template('transactions_record.html', transactions=transactions)

# ------------------ PRINT TRANSACTIONS RECORD PDF ------------------ #
@routes.route('/print_transactions_record')
@login_required
def print_transactions_record():
    if current_user.role not in ['accountant', 'admin', 'superuser']:
        abort(403)

    transactions = Transaction.query.join(Transaction.fee_record).join(FeeRecord.student).order_by(Transaction.payment_date.desc()).all()

    buffer = BytesIO()
    width, height = letter
    p = canvas.Canvas(buffer, pagesize=letter)

    # Title
    p.setFont("Helvetica-Bold", 16)
    p.drawCentredString(width / 2.0, height - 50, "Transaction Records")
    p.setFont("Helvetica", 10)
    y = height - 80

    # Table header
    headers = [
        "Student ID", "Student Name", "Payment Date", "Amount (₹)", "Payment Mode",
        "Fee Designation", "Transaction ID", "Bank Name", "Remarks", "Status"
    ]
    x_positions = [30, 100, 200, 270, 340, 410, 480, 550, 620, 690]
    for i, header in enumerate(headers):
        p.drawString(x_positions[i], y, header)
    y -= 18

    # Table rows
    p.setFont("Helvetica", 9)
    for txn in transactions:
        if y < 60:
            p.showPage()
            p.setFont("Helvetica-Bold", 16)
            p.drawCentredString(width / 2.0, height - 50, "Transaction Records (contd)")
            p.setFont("Helvetica", 10)
            y = height - 80
            for i, header in enumerate(headers):
                p.drawString(x_positions[i], y, header)
            y -= 18
            p.setFont("Helvetica", 9)

        student_id = txn.fee_record.student.student_id
        student_name = txn.fee_record.student.student_name
        payment_date = txn.payment_date.strftime('%d-%m-%Y') if txn.payment_date else '-'
        amount = f"{txn.amount:.2f}"
        payment_mode = txn.payment_method or '-'
        fee_designation = txn.fee_type or '-'
        transaction_id = txn.transaction_id if txn.payment_method != 'Cash' else ''
        bank_name = txn.bank_name if txn.payment_method != 'Cash' else ''
        remarks = txn.remarks or '-'
        status = txn.status.capitalize()

        values = [
            str(student_id), str(student_name), payment_date, amount, payment_mode,
            fee_designation, str(transaction_id), str(bank_name), remarks, status
        ]
        for i, value in enumerate(values):
            p.drawString(x_positions[i], y, value)
        y -= 16

    p.setFont("Helvetica", 8)
    p.drawString(30, 30, f"Generated: {datetime.now().strftime('%d-%m-%Y %H:%M')}")
    p.drawRightString(width - 30, 30, "Page 1")
    p.save()
    buffer.seek(0)
    return send_file(
        buffer,
        as_attachment=True,
        download_name="transaction_records.pdf",
        mimetype="application/pdf"
    )


@routes.route('/api/fee_breakdown/<int:student_id>/<int:academic_year>', methods=['GET'])
@login_required
def api_fee_breakdown(student_id, academic_year):
    if current_user.role != "accountant":
        return jsonify({"success": False, "error": "Unauthorized"}), 403

    try:
        breakdown_data = get_fee_breakdown(student_id, academic_year)
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 404

    response = {
        "success": True,
        "student_id": student_id,
        "academic_year": academic_year,
        "total_fee": breakdown_data["total_fee"],
        "components": breakdown_data["breakdown"]
    }
    return jsonify(response)

from io import BytesIO
from flask import send_file, request, abort
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader
import os
import datetime as dt

@routes.route('/print_due_list')
@login_required
def print_due_list():
    if current_user.role != "accountant":
        abort(403)

    batch = request.args.get("batch")
    department = request.args.get("department")
    academic_year = request.args.get("academic_year")

    # Query due list
    query = (
        db.session.query(
            Student.student_id,
            Student.student_name.label("name"),
            Student.batch,
            Student.department,
            FeeRecord.academic_year,
            FeeRecord.due_amount
        )
        .join(FeeRecord, FeeRecord.student_id == Student.id)
        .filter(FeeRecord.due_amount > 0)
    )
    if batch:
        query = query.filter(Student.batch == batch)
    if department:
        query = query.filter(Student.department == department)
    if academic_year:
        query = query.filter(FeeRecord.academic_year == academic_year)
    due_list = query.all()

    # PDF generation
    buffer = BytesIO()
    width, height = A4
    p = canvas.Canvas(buffer, pagesize=A4)
    logo_path = os.path.join(os.path.dirname(__file__), '../static/logo.png')
    if os.path.exists(logo_path):
        p.drawImage(ImageReader(logo_path), 20, height - 70, width=50, height=50, mask='auto')
    p.setFont("Times-Bold", 20)
    p.drawCentredString(width / 2.0, height - 40, "Madha Engineering College")
    p.setFont("Times-Roman", 13)
    title = f"Due List for {department or '-'}, {batch or '-'} Year-{academic_year or '-'}"
    p.drawCentredString(width / 2.0, height - 70, title)

    # Table header
    y = height - 110
    p.setFont("Times-Bold", 11)
    p.drawString(30, y, "Student ID")
    p.drawString(110, y, "Name")
    p.drawString(250, y, "Batch")
    p.drawString(310, y, "Department")
    p.drawString(400, y, "Year")
    p.drawString(460, y, "Due (Rs.)")
    y -= 20
    p.setFont("Times-Roman", 10)

    # Table rows
    row_height = 18
    page = 1
    for idx, student in enumerate(due_list):
        if y < 60:
            # Footer
            p.setFont("Times-Roman", 9)
            p.drawString(30, 30, f"Generated: {dt.datetime.now().strftime('%d-%m-%Y %H:%M')}")
            p.drawRightString(width - 30, 30, f"Page {page}")
            p.showPage()
            # Header for new page
            if os.path.exists(logo_path):
                p.drawImage(ImageReader(logo_path), 20, height - 70, width=50, height=50, mask='auto')
            p.setFont("Times-Bold", 20)
            p.drawCentredString(width / 2.0, height - 40, "Madha Engineering College")
            p.setFont("Times-Roman", 13)
            p.drawCentredString(width / 2.0, height - 70, title)
            y = height - 110
            p.setFont("Times-Bold", 11)
            p.drawString(30, y, "Student ID")
            p.drawString(110, y, "Name")
            p.drawString(250, y, "Batch")
            p.drawString(310, y, "Department")
            p.drawString(400, y, "Year")
            p.drawString(460, y, "Due (Rs.)")
            y -= 20
            p.setFont("Times-Roman", 10)
            page += 1
        p.drawString(30, y, str(student.student_id))
        p.drawString(110, y, str(student.name))
        p.drawString(250, y, str(student.batch))
        p.drawString(310, y, str(student.department))
        p.drawString(400, y, str(student.academic_year))
        p.drawString(460, y, f"{student.due_amount:,.2f}")
        y -= row_height
    # Final footer
    p.setFont("Times-Roman", 9)
    p.drawString(30, 30, f"Generated: {dt.datetime.now().strftime('%d-%m-%Y %H:%M')}")
    p.drawRightString(width - 30, 30, f"Page {page}")
    p.save()
    buffer.seek(0)
    return send_file(
        buffer,
        as_attachment=True,
        download_name=f"due_list_{department or 'all'}_{batch or 'all'}_{academic_year or 'all'}.pdf",
        mimetype="application/pdf"
    )