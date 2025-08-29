#utils.py
from datetime import datetime
from __init__ import db
from models import FeeRecord, Transaction, Student, FeePolicy, TransportRoute
import json


def get_fee_breakdown(student_id, academic_year):
    """
    Returns a detailed breakdown of fees applicable to the student
    for the given academic year, including tuition, hostel, transport, etc.
    """
    student = Student.query.get(student_id)
    if not student:
        raise ValueError("Student not found")

    policy = FeePolicy.query.filter_by(
        batch=student.batch,
        department=student.department,
        academic_year=academic_year
    ).first()
    if not policy:
        raise ValueError("No fee policy found for this batch/year")

    breakdown = []
    total_fee = 0.0

    # Tuition: always applies
    breakdown.append({"name": "Tuition Fee", "amount": policy.tuition_fee})
    total_fee += policy.tuition_fee

    # Hostel or Transport conditional
    if student.hostel_status == "hostel":
        breakdown.append({"name": "Hostel Fee", "amount": policy.hostel_fee})
        total_fee += policy.hostel_fee
    elif student.hostel_status == "day_scholar":
        # Look up transport fee from the new table based on student's transport info
        transport_route = TransportRoute.query.filter_by(
            policy_id=policy.id,
            route_name=student.transport_info
        ).first()

        if transport_route:
            breakdown.append({"name": f"Transport Fee ({transport_route.route_name})", "amount": transport_route.fee})
            total_fee += transport_route.fee
        else:
            breakdown.append({"name": "Transport Fee", "amount": 0.0}) # No matching route found

    return {"total_fee": total_fee, "breakdown": breakdown}


def apply_fee_policy(student_id, academic_year):
    """
    Create a FeeRecord for the student based on policy and conditional fees.
    """
    student = Student.query.get(student_id)
    if not student:
        raise ValueError("Student not found")

    breakdown_data = get_fee_breakdown(student_id, academic_year)
    new_record = FeeRecord(
        student_id=student_id,
        academic_year=academic_year,
        total_fee=breakdown_data["total_fee"],
        due_amount=breakdown_data["total_fee"],
        amount_paid=0.0,
        overpayment=0.0,
        fee_breakdown=json.dumps(breakdown_data["breakdown"])
    )
    db.session.add(new_record)
    db.session.commit()
    return new_record


def record_payment(
    fee_record_id,
    amount,
    fee_type=None,
    remarks=None,
    receipt_no=None,
    payment_method=None,
    transaction_id=None,
    bank_name=None,
    payment_date=None
):
    """
    Records a payment for a given fee record.
    Returns the Transaction object.
    The transaction is saved but not committed.
    """
    fee_record = FeeRecord.query.get(fee_record_id)
    if not fee_record:
        raise ValueError("Fee record not found")

    transaction = Transaction(
        fee_record_id=fee_record_id,
        amount=amount,
        fee_type=fee_type,
        payment_method=payment_method or "Cash",
        remarks=remarks or "",
        receipt_no=receipt_no or "",
        transaction_id=transaction_id or "",
        bank_name=bank_name or "",
        payment_date=payment_date
    )

    db.session.add(transaction)
    return transaction


def update_fee_record_with_transaction(record: FeeRecord, amount: float):
    """
    Apply a payment amount to a FeeRecord, handle overpayment,
    and create next academic year records if needed.
    """
    current_overpayment = record.overpayment
    record.overpayment = 0.0 # Clear old overpayment before calculating new one

    total_amount_to_apply = amount + current_overpayment
    remaining_due = record.total_fee - record.amount_paid
    amount_applied_to_current = min(total_amount_to_apply, remaining_due)

    record.amount_paid += amount_applied_to_current
    record.due_amount = max(record.total_fee - record.amount_paid, 0)
    record.overpayment = total_amount_to_apply - amount_applied_to_current

    # If there is overpayment, carry it over to the next academic year
    if record.overpayment > 0:
        next_year = record.academic_year + 1
        student = record.student
        
        # Check if the student is eligible for the next year
        if (next_year - int(student.batch) + 1) <= student.course_duration:
            next_record = FeeRecord.query.filter_by(
                student_id=record.student_id,
                academic_year=next_year
            ).first()

            if not next_record:
                next_record = apply_fee_policy(record.student_id, next_year)
            
            # Recursively apply the overpayment to the next record
            update_fee_record_with_transaction(next_record, record.overpayment)
        
    db.session.commit() # Commit changes to the database