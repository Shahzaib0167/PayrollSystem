import os
import re
import calendar
import logging
from datetime import datetime, date
from functools import wraps

from flask import Flask, render_template, redirect, url_for, flash, request, send_file, abort, jsonify, g
from flask_login import LoginManager, login_user, logout_user, login_required, current_user
from flask_wtf import CSRFProtect
from flask_wtf.csrf import CSRFError
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

from config import config
from models import db, User, Department, Employee, Attendance, SalaryStructure, Payroll, Payslip, AuditLog
from pdf_generator import generate_payslip_pdf

# ─── Logging ─────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[logging.StreamHandler(), logging.FileHandler('payroll.log')]
)
logger = logging.getLogger(__name__)

# ─── App Setup ───────────────────────────────────────────────────────────────

app = Flask(__name__)
app.config.from_object(config)
os.makedirs(app.config['PAYSLIP_DIR'], exist_ok=True)

db.init_app(app)
csrf = CSRFProtect(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'
login_manager.login_message_category = 'warning'

limiter = Limiter(
    key_func=get_remote_address,
    app=app,
    default_limits=["200 per hour"],
    storage_uri="memory://"
)

# ─── Security Headers ────────────────────────────────────────────────────────

@app.after_request
def set_security_headers(response):
    response.headers['X-Frame-Options'] = 'SAMEORIGIN'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-XSS-Protection'] = '1; mode=block'
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    response.headers['Content-Security-Policy'] = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://cdn.jsdelivr.net; "
        "font-src 'self' https://fonts.gstatic.com; "
        "img-src 'self' data:; "
        "connect-src 'self';"
    )
    return response

# ─── Audit Logging ────────────────────────────────────────────────────────────

def audit(action, resource=None, resource_id=None, details=None):
    try:
        log = AuditLog(
            user_id=current_user.id if current_user.is_authenticated else None,
            action=action,
            resource=resource,
            resource_id=resource_id,
            details=details,
            ip_address=request.remote_addr
        )
        db.session.add(log)
        db.session.commit()
    except Exception:
        pass

# ─── Input Validation Helpers ────────────────────────────────────────────────

def validate_month(value):
    try:
        m = int(value)
        if 1 <= m <= 12:
            return m
    except (TypeError, ValueError):
        pass
    return None

def validate_year(value):
    try:
        y = int(value)
        if 2000 <= y <= 2100:
            return y
    except (TypeError, ValueError):
        pass
    return None

def validate_working_days(value):
    try:
        d = int(value)
        if 1 <= d <= 31:
            return d
    except (TypeError, ValueError):
        pass
    return None

def validate_positive_float(value):
    try:
        f = float(value)
        if f >= 0:
            return f
    except (TypeError, ValueError):
        pass
    return None

def validate_cnic(value):
    pattern = r'^\d{5}-\d{7}-\d$'
    return bool(re.match(pattern, value.strip())) if value else False

def validate_email(value):
    pattern = r'^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}$'
    return bool(re.match(pattern, value.strip())) if value else False

# ─── Role Decorators ─────────────────────────────────────────────────────────

def roles_required(*roles):
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if not current_user.is_authenticated or current_user.role not in roles:
                abort(403)
            return f(*args, **kwargs)
        return decorated_function
    return decorator

# ─── Login Manager ───────────────────────────────────────────────────────────

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

# ─── Context Processor ───────────────────────────────────────────────────────

@app.context_processor
def inject_globals():
    return {
        'now': datetime.utcnow(),
        'calendar': calendar
    }

# ─── Auth Routes ─────────────────────────────────────────────────────────────

@app.route('/', methods=['GET', 'POST'])
@app.route('/login', methods=['GET', 'POST'])
@limiter.limit("20 per minute", methods=["POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    if request.method == 'POST':
        username = request.form.get('username', '').strip()[:80]
        password = request.form.get('password', '')
        if not username or not password:
            flash('Username and password are required.', 'danger')
            return render_template('login.html')

        user = User.query.filter_by(username=username).first()

        if user and user.is_locked():
            flash('Account temporarily locked due to too many failed attempts. Please try again later.', 'danger')
            logger.warning(f"Locked account login attempt: {username} from {request.remote_addr}")
            return render_template('login.html')

        if user and user.is_active and user.check_password(password):
            user.record_successful_login()
            login_user(user, remember=False)
            app.permanent_session_lifetime = app.config['PERMANENT_SESSION_LIFETIME']
            audit('LOGIN', 'user', user.id)
            logger.info(f"User {username} logged in from {request.remote_addr}")
            next_page = request.args.get('next')
            if next_page and next_page.startswith('/'):
                return redirect(next_page)
            return redirect(url_for('dashboard'))

        if user:
            user.record_failed_login(
                app.config['MAX_LOGIN_ATTEMPTS'],
                app.config['LOCKOUT_MINUTES']
            )
        flash('Invalid username or password.', 'danger')
        logger.warning(f"Failed login for {username} from {request.remote_addr}")
    return render_template('login.html')


@app.route('/logout')
@login_required
def logout():
    audit('LOGOUT', 'user', current_user.id)
    logout_user()
    flash('You have been signed out securely.', 'info')
    return redirect(url_for('login'))

# ─── Dashboard ───────────────────────────────────────────────────────────────

@app.route('/dashboard')
@login_required
def dashboard():
    stats = {}
    if current_user.role in ['admin', 'hr', 'payroll']:
        stats['total_employees'] = Employee.query.filter_by(status='active').count()
        stats['total_departments'] = Department.query.count()
        now = datetime.utcnow()
        stats['payroll_this_month'] = Payroll.query.filter_by(month=now.month, year=now.year).count()
        stats['total_payroll'] = db.session.query(db.func.sum(Payroll.net_salary)).filter_by(
            month=now.month, year=now.year).scalar() or 0
        today = date.today()
        stats['present_today'] = Attendance.query.filter_by(date=today, status='present').count()
        stats['absent_today'] = Attendance.query.filter_by(date=today, status='absent').count()
        departments = Department.query.all()
        dept_data = []
        for d in departments:
            count = Employee.query.filter_by(department_id=d.id, status='active').count()
            dept_data.append({'name': d.name, 'count': count})
        stats['dept_data'] = dept_data
        recent_payrolls = Payroll.query.order_by(Payroll.generated_at.desc()).limit(5).all()
        stats['recent_payrolls'] = recent_payrolls
        # Monthly payroll trend (last 6 months)
        monthly_trend = []
        for i in range(5, -1, -1):
            m = (now.month - i - 1) % 12 + 1
            y = now.year if (now.month - i) > 0 else now.year - 1
            total = db.session.query(db.func.sum(Payroll.net_salary)).filter_by(month=m, year=y).scalar() or 0
            monthly_trend.append({'month': calendar.month_abbr[m], 'total': round(total, 2)})
        stats['monthly_trend'] = monthly_trend
    elif current_user.role == 'employee':
        emp = Employee.query.get(current_user.employee_id)
        if emp:
            payrolls = Payroll.query.filter_by(employee_id=emp.id).order_by(
                Payroll.year.desc(), Payroll.month.desc()).limit(6).all()
            today = date.today()
            att_today = Attendance.query.filter_by(employee_id=emp.id, date=today).first()
            # Attendance this month
            month_att = Attendance.query.filter_by(employee_id=emp.id).filter(
                db.extract('month', Attendance.date) == today.month,
                db.extract('year', Attendance.date) == today.year
            ).all()
            stats['employee'] = emp
            stats['payrolls'] = payrolls
            stats['att_today'] = att_today
            stats['present_count'] = sum(1 for a in month_att if a.status == 'present')
            stats['absent_count'] = sum(1 for a in month_att if a.status == 'absent')
            stats['leave_count'] = sum(1 for a in month_att if a.status == 'leave')
    return render_template('dashboard.html', stats=stats)

# ─── AI Assist Endpoint ───────────────────────────────────────────────────────

@app.route('/api/ai-assist', methods=['POST'])
@login_required
@limiter.limit("30 per hour")
def ai_assist():
    try:
        import anthropic
        data = request.get_json()
        if not data or 'message' not in data:
            return jsonify({'error': 'No message provided'}), 400

        user_message = str(data['message'])[:500]
        api_key = app.config.get('ANTHROPIC_API_KEY', '')

        if not api_key:
            # Fallback smart responses without API
            return jsonify({'response': _smart_fallback(user_message)}), 200

        # Build context from real data
        now = datetime.utcnow()
        emp_count = Employee.query.filter_by(status='active').count()
        dept_count = Department.query.count()
        total_payroll = db.session.query(db.func.sum(Payroll.net_salary)).filter_by(
            month=now.month, year=now.year).scalar() or 0
        present_today = Attendance.query.filter_by(date=date.today(), status='present').count()

        system_prompt = f"""You are PayrollPro AI, an intelligent HR and payroll assistant.
Current system data:
- Active employees: {emp_count}
- Departments: {dept_count}
- This month's total payroll: PKR {total_payroll:,.0f}
- Present today: {present_today}
- Current date: {now.strftime('%B %d, %Y')}
- User role: {current_user.role}

Provide concise, helpful responses about payroll, HR, attendance, and system insights.
Keep responses under 200 words. Be professional and data-driven."""

        client = anthropic.Anthropic(api_key=api_key)
        message = client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=300,
            system=system_prompt,
            messages=[{"role": "user", "content": user_message}]
        )
        return jsonify({'response': message.content[0].text}), 200

    except Exception as e:
        logger.error(f"AI assist error: {e}")
        return jsonify({'response': _smart_fallback(data.get('message', ''))}), 200


def _smart_fallback(message):
    msg = message.lower()
    now = datetime.utcnow()
    if any(w in msg for w in ['payroll', 'salary', 'pay']):
        total = db.session.query(db.func.sum(Payroll.net_salary)).filter_by(
            month=now.month, year=now.year).scalar() or 0
        count = Payroll.query.filter_by(month=now.month, year=now.year).count()
        return f"This month's payroll covers {count} employees with a total net payout of PKR {total:,.0f}. Navigate to Payroll to view or generate payrolls."
    if any(w in msg for w in ['attendance', 'absent', 'present']):
        present = Attendance.query.filter_by(date=date.today(), status='present').count()
        absent = Attendance.query.filter_by(date=date.today(), status='absent').count()
        return f"Today's attendance: {present} present, {absent} absent. Visit the Attendance section to mark or review records."
    if any(w in msg for w in ['employee', 'staff', 'team']):
        count = Employee.query.filter_by(status='active').count()
        return f"There are currently {count} active employees in the system. Use the Employees section to manage records."
    if any(w in msg for w in ['department', 'dept']):
        count = Department.query.count()
        return f"The system has {count} departments. Manage them from the Departments section."
    return "I'm PayrollPro AI. Ask me about payroll summaries, attendance stats, employee info, or how to use the system. Configure your Anthropic API key for full AI capabilities."


@app.route('/api/payroll-insights')
@login_required
@roles_required('admin', 'payroll', 'hr')
def payroll_insights():
    now = datetime.utcnow()
    months_data = []
    for i in range(5, -1, -1):
        m = (now.month - i - 1) % 12 + 1
        y = now.year if (now.month - i) > 0 else now.year - 1
        total = db.session.query(db.func.sum(Payroll.net_salary)).filter_by(month=m, year=y).scalar() or 0
        count = Payroll.query.filter_by(month=m, year=y).count()
        months_data.append({
            'month': calendar.month_abbr[m],
            'total': round(float(total), 2),
            'count': count
        })
    dept_data = []
    for dept in Department.query.all():
        emp_ids = [e.id for e in dept.employees if e.status == 'active']
        if emp_ids:
            total = db.session.query(db.func.sum(Payroll.net_salary)).filter(
                Payroll.employee_id.in_(emp_ids),
                Payroll.month == now.month,
                Payroll.year == now.year
            ).scalar() or 0
            dept_data.append({'dept': dept.name, 'total': round(float(total), 2)})
    return jsonify({'months': months_data, 'departments': dept_data})

# ─── Department Management ───────────────────────────────────────────────────

@app.route('/departments')
@login_required
@roles_required('admin', 'hr')
def departments():
    depts = Department.query.all()
    return render_template('departments/index.html', departments=depts)


@app.route('/departments/add', methods=['GET', 'POST'])
@login_required
@roles_required('admin', 'hr')
def add_department():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()[:100]
        desc = request.form.get('description', '').strip()[:500]
        if not name:
            flash('Department name is required.', 'danger')
        elif Department.query.filter_by(name=name).first():
            flash('Department already exists.', 'danger')
        else:
            try:
                dept = Department(name=name, description=desc)
                db.session.add(dept)
                db.session.commit()
                audit('CREATE', 'department', dept.id, f'Created: {name}')
                flash(f'Department "{name}" created successfully.', 'success')
                return redirect(url_for('departments'))
            except Exception as e:
                db.session.rollback()
                logger.error(f"Create department error: {e}")
                flash('Error creating department.', 'danger')
    return render_template('departments/form.html', dept=None)


@app.route('/departments/edit/<int:dept_id>', methods=['GET', 'POST'])
@login_required
@roles_required('admin', 'hr')
def edit_department(dept_id):
    dept = Department.query.get_or_404(dept_id)
    if request.method == 'POST':
        name = request.form.get('name', '').strip()[:100]
        desc = request.form.get('description', '').strip()[:500]
        if not name:
            flash('Department name is required.', 'danger')
        else:
            try:
                dept.name = name
                dept.description = desc
                db.session.commit()
                audit('UPDATE', 'department', dept.id, f'Updated: {name}')
                flash('Department updated successfully.', 'success')
                return redirect(url_for('departments'))
            except Exception as e:
                db.session.rollback()
                logger.error(f"Update department error: {e}")
                flash('Error updating department.', 'danger')
    return render_template('departments/form.html', dept=dept)


@app.route('/departments/delete/<int:dept_id>', methods=['POST'])
@login_required
@roles_required('admin')
def delete_department(dept_id):
    dept = Department.query.get_or_404(dept_id)
    if dept.employees:
        flash('Cannot delete department with employees.', 'danger')
    else:
        try:
            db.session.delete(dept)
            db.session.commit()
            audit('DELETE', 'department', dept_id, f'Deleted: {dept.name}')
            flash('Department deleted.', 'success')
        except Exception as e:
            db.session.rollback()
            logger.error(f"Delete department error: {e}")
            flash('Error deleting department.', 'danger')
    return redirect(url_for('departments'))

# ─── Employee Management ──────────────────────────────────────────────────────

@app.route('/employees')
@login_required
@roles_required('admin', 'hr', 'payroll')
def employees():
    q = request.args.get('q', '').strip()[:100]
    dept_id = request.args.get('dept', '').strip()
    page = request.args.get('page', 1, type=int)
    query = Employee.query
    if q:
        query = query.filter(
            db.or_(
                Employee.full_name.ilike(f'%{q}%'),
                Employee.employee_code.ilike(f'%{q}%')
            )
        )
    if dept_id and dept_id.isdigit():
        query = query.filter_by(department_id=int(dept_id))
    pagination = query.order_by(Employee.full_name).paginate(page=page, per_page=20, error_out=False)
    depts = Department.query.all()
    return render_template('employees/index.html', pagination=pagination,
                           employees=pagination.items, departments=depts, q=q, dept_id=dept_id)


@app.route('/employees/add', methods=['GET', 'POST'])
@login_required
@roles_required('admin', 'hr')
def add_employee():
    depts = Department.query.all()
    if request.method == 'POST':
        errors = []
        emp_code = request.form.get('employee_code', '').strip()[:20]
        full_name = request.form.get('full_name', '').strip()[:150]
        cnic = request.form.get('cnic', '').strip()[:20]
        email = request.form.get('email', '').strip()[:150]
        phone = request.form.get('phone', '').strip()[:20]
        designation = request.form.get('designation', '').strip()[:100]
        bank_account = request.form.get('bank_account', '').strip()[:50]
        dept_id_str = request.form.get('department_id', '')
        joining_date_str = request.form.get('joining_date', '')
        basic_salary_str = request.form.get('basic_salary', '')
        username = request.form.get('username', '').strip()[:80]
        password = request.form.get('password', '')

        if not emp_code: errors.append('Employee code is required.')
        if not full_name: errors.append('Full name is required.')
        if not validate_email(email): errors.append('Valid email is required.')
        if not validate_cnic(cnic): errors.append('Valid CNIC format required (XXXXX-XXXXXXX-X).')

        basic_salary = validate_positive_float(basic_salary_str)
        if basic_salary is None: errors.append('Valid positive basic salary is required.')

        dept_id = int(dept_id_str) if dept_id_str.isdigit() else None
        if not dept_id or not Department.query.get(dept_id):
            errors.append('Valid department is required.')

        try:
            joining_date = datetime.strptime(joining_date_str, '%Y-%m-%d').date()
        except ValueError:
            errors.append('Valid joining date is required.')
            joining_date = None

        if Employee.query.filter_by(employee_code=emp_code).first():
            errors.append('Employee code already exists.')
        if Employee.query.filter_by(cnic=cnic).first():
            errors.append('CNIC already registered.')
        if Employee.query.filter_by(email=email).first():
            errors.append('Email already registered.')
        if username and User.query.filter_by(username=username).first():
            errors.append('Username already exists.')
        if username and len(password) < 8:
            errors.append('Password must be at least 8 characters.')

        if errors:
            for e in errors:
                flash(e, 'danger')
        else:
            try:
                emp = Employee(
                    employee_code=emp_code, full_name=full_name, cnic=cnic,
                    email=email, phone=phone, department_id=dept_id,
                    designation=designation, joining_date=joining_date,
                    basic_salary=basic_salary, bank_account=bank_account, status='active'
                )
                db.session.add(emp)
                db.session.flush()
                if username and password:
                    user = User(username=username, role='employee', employee_id=emp.id)
                    user.set_password(password)
                    db.session.add(user)
                db.session.commit()
                audit('CREATE', 'employee', emp.id, f'Added: {full_name}')
                flash(f'Employee "{full_name}" added successfully.', 'success')
                return redirect(url_for('employees'))
            except Exception as e:
                db.session.rollback()
                logger.error(f"Add employee error: {e}")
                flash('Error adding employee. Please try again.', 'danger')
    return render_template('employees/form.html', emp=None, departments=depts)


@app.route('/employees/view/<int:emp_id>')
@login_required
@roles_required('admin', 'hr', 'payroll')
def view_employee(emp_id):
    emp = Employee.query.get_or_404(emp_id)
    payrolls = Payroll.query.filter_by(employee_id=emp_id).order_by(
        Payroll.year.desc(), Payroll.month.desc()).limit(12).all()
    attendance = Attendance.query.filter_by(employee_id=emp_id).order_by(
        Attendance.date.desc()).limit(30).all()
    salary_struct = SalaryStructure.query.filter_by(employee_id=emp_id, is_active=True).first()
    return render_template('employees/view.html', emp=emp, payrolls=payrolls,
                           attendance=attendance, salary_struct=salary_struct)


@app.route('/employees/edit/<int:emp_id>', methods=['GET', 'POST'])
@login_required
@roles_required('admin', 'hr')
def edit_employee(emp_id):
    emp = Employee.query.get_or_404(emp_id)
    depts = Department.query.all()
    if request.method == 'POST':
        errors = []
        full_name = request.form.get('full_name', '').strip()[:150]
        cnic = request.form.get('cnic', '').strip()[:20]
        email = request.form.get('email', '').strip()[:150]
        phone = request.form.get('phone', '').strip()[:20]
        designation = request.form.get('designation', '').strip()[:100]
        bank_account = request.form.get('bank_account', '').strip()[:50]
        dept_id_str = request.form.get('department_id', '')
        joining_date_str = request.form.get('joining_date', '')
        basic_salary_str = request.form.get('basic_salary', '')
        status = request.form.get('status', 'active')

        if not full_name: errors.append('Full name is required.')
        if not validate_email(email): errors.append('Valid email is required.')
        if not validate_cnic(cnic): errors.append('Valid CNIC required.')

        basic_salary = validate_positive_float(basic_salary_str)
        if basic_salary is None: errors.append('Valid basic salary is required.')

        dept_id = int(dept_id_str) if dept_id_str.isdigit() else None
        if not dept_id: errors.append('Valid department is required.')

        try:
            joining_date = datetime.strptime(joining_date_str, '%Y-%m-%d').date()
        except ValueError:
            errors.append('Valid joining date required.')
            joining_date = None

        existing_cnic = Employee.query.filter_by(cnic=cnic).first()
        if existing_cnic and existing_cnic.id != emp_id:
            errors.append('CNIC already registered to another employee.')
        existing_email = Employee.query.filter_by(email=email).first()
        if existing_email and existing_email.id != emp_id:
            errors.append('Email already registered to another employee.')

        if status not in ['active', 'inactive']:
            errors.append('Invalid status.')

        if errors:
            for e in errors:
                flash(e, 'danger')
        else:
            try:
                emp.full_name = full_name
                emp.cnic = cnic
                emp.email = email
                emp.phone = phone
                emp.department_id = dept_id
                emp.designation = designation
                emp.joining_date = joining_date
                emp.basic_salary = basic_salary
                emp.bank_account = bank_account
                emp.status = status
                db.session.commit()
                audit('UPDATE', 'employee', emp.id, f'Updated: {full_name}')
                flash('Employee updated successfully.', 'success')
                return redirect(url_for('employees'))
            except Exception as e:
                db.session.rollback()
                logger.error(f"Edit employee error: {e}")
                flash('Error updating employee.', 'danger')
    return render_template('employees/form.html', emp=emp, departments=depts)


@app.route('/employees/delete/<int:emp_id>', methods=['POST'])
@login_required
@roles_required('admin')
def delete_employee(emp_id):
    emp = Employee.query.get_or_404(emp_id)
    try:
        emp.status = 'inactive'
        db.session.commit()
        audit('DEACTIVATE', 'employee', emp.id, f'Deactivated: {emp.full_name}')
        flash(f'Employee "{emp.full_name}" deactivated.', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Error deactivating employee.', 'danger')
    return redirect(url_for('employees'))


@app.route('/employees/activate/<int:emp_id>', methods=['POST'])
@login_required
@roles_required('admin', 'hr')
def activate_employee(emp_id):
    emp = Employee.query.get_or_404(emp_id)
    try:
        emp.status = 'active'
        db.session.commit()
        audit('ACTIVATE', 'employee', emp.id, f'Activated: {emp.full_name}')
        flash(f'Employee "{emp.full_name}" activated.', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Error activating employee.', 'danger')
    return redirect(url_for('employees'))

# ─── Attendance Management ────────────────────────────────────────────────────

@app.route('/attendance')
@login_required
@roles_required('admin', 'hr')
def attendance():
    selected_date = request.args.get('date', date.today().isoformat())
    try:
        sel_date = datetime.strptime(selected_date, '%Y-%m-%d').date()
        if sel_date > date.today():
            sel_date = date.today()
    except ValueError:
        sel_date = date.today()
    emps = Employee.query.filter_by(status='active').order_by(Employee.full_name).all()
    records = {a.employee_id: a for a in Attendance.query.filter_by(date=sel_date).all()}
    return render_template('attendance/index.html', employees=emps, records=records,
                           selected_date=sel_date)


@app.route('/attendance/mark', methods=['POST'])
@login_required
@roles_required('admin', 'hr')
def mark_attendance():
    sel_date_str = request.form.get('date', '')
    try:
        sel_date = datetime.strptime(sel_date_str, '%Y-%m-%d').date()
    except ValueError:
        flash('Invalid date.', 'danger')
        return redirect(url_for('attendance'))

    valid_statuses = {'present', 'absent', 'leave', 'half_day'}
    emps = Employee.query.filter_by(status='active').all()
    try:
        for emp in emps:
            status = request.form.get(f'status_{emp.id}', 'absent')
            if status not in valid_statuses:
                status = 'absent'
            check_in = request.form.get(f'checkin_{emp.id}', '')[:10]
            check_out = request.form.get(f'checkout_{emp.id}', '')[:10]
            existing = Attendance.query.filter_by(employee_id=emp.id, date=sel_date).first()
            if existing:
                existing.status = status
                existing.check_in = check_in
                existing.check_out = check_out
            else:
                att = Attendance(employee_id=emp.id, date=sel_date, status=status,
                                 check_in=check_in, check_out=check_out)
                db.session.add(att)
        db.session.commit()
        audit('MARK_ATTENDANCE', 'attendance', None, f'Date: {sel_date_str}')
        flash('Attendance saved successfully.', 'success')
    except Exception as e:
        db.session.rollback()
        logger.error(f"Mark attendance error: {e}")
        flash('Error saving attendance.', 'danger')
    return redirect(url_for('attendance', date=sel_date_str))


@app.route('/attendance/history/<int:emp_id>')
@login_required
@roles_required('admin', 'hr', 'payroll')
def attendance_history(emp_id):
    emp = Employee.query.get_or_404(emp_id)
    month = validate_month(request.args.get('month', date.today().month)) or date.today().month
    year = validate_year(request.args.get('year', date.today().year)) or date.today().year
    records = Attendance.query.filter_by(employee_id=emp_id).filter(
        db.extract('month', Attendance.date) == month,
        db.extract('year', Attendance.date) == year
    ).order_by(Attendance.date).all()
    return render_template('attendance/history.html', emp=emp, records=records,
                           month=month, year=year)

# ─── Salary Structure ─────────────────────────────────────────────────────────

@app.route('/salary')
@login_required
@roles_required('admin', 'payroll')
def salary_structures():
    emps = Employee.query.filter_by(status='active').order_by(Employee.full_name).all()
    return render_template('salary/index.html', employees=emps)


@app.route('/salary/assign/<int:emp_id>', methods=['GET', 'POST'])
@login_required
@roles_required('admin', 'payroll')
def assign_salary(emp_id):
    emp = Employee.query.get_or_404(emp_id)
    existing = SalaryStructure.query.filter_by(employee_id=emp_id, is_active=True).first()
    if request.method == 'POST':
        errors = []
        fields = {}
        for field in ['house_allowance', 'medical_allowance', 'transport_allowance',
                      'tax', 'loan_deduction', 'other_deductions']:
            val = validate_positive_float(request.form.get(field, 0))
            if val is None:
                errors.append(f'{field.replace("_", " ").title()} must be a non-negative number.')
            else:
                fields[field] = val
        try:
            eff_from = datetime.strptime(request.form.get('effective_from', ''), '%Y-%m-%d').date()
        except ValueError:
            errors.append('Valid effective from date is required.')
            eff_from = None

        if errors:
            for e in errors:
                flash(e, 'danger')
        else:
            try:
                if existing:
                    existing.is_active = False
                struct = SalaryStructure(
                    employee_id=emp_id,
                    effective_from=eff_from,
                    is_active=True,
                    **fields
                )
                db.session.add(struct)
                db.session.commit()
                audit('ASSIGN_SALARY', 'salary_structure', struct.id, f'Employee: {emp_id}')
                flash('Salary structure assigned successfully.', 'success')
                return redirect(url_for('salary_structures'))
            except Exception as e:
                db.session.rollback()
                logger.error(f"Assign salary error: {e}")
                flash('Error assigning salary structure.', 'danger')
    return render_template('salary/form.html', emp=emp, existing=existing)

# ─── Payroll Processing ───────────────────────────────────────────────────────

@app.route('/payroll')
@login_required
@roles_required('admin', 'payroll')
def payroll_list():
    month = validate_month(request.args.get('month', date.today().month)) or date.today().month
    year = validate_year(request.args.get('year', date.today().year)) or date.today().year
    payrolls = Payroll.query.filter_by(month=month, year=year).all()
    total_gross = sum(p.gross_salary for p in payrolls)
    total_net = sum(p.net_salary for p in payrolls)
    return render_template('payroll/index.html', payrolls=payrolls, month=month, year=year,
                           total_gross=total_gross, total_net=total_net)


@app.route('/payroll/generate', methods=['GET', 'POST'])
@login_required
@roles_required('admin', 'payroll')
def generate_payroll():
    if request.method == 'POST':
        month = validate_month(request.form.get('month'))
        year = validate_year(request.form.get('year'))
        working_days = validate_working_days(request.form.get('working_days', 26))

        if not month:
            flash('Valid month (1-12) is required.', 'danger')
            return render_template('payroll/generate.html')
        if not year:
            flash('Valid year is required.', 'danger')
            return render_template('payroll/generate.html')
        if not working_days:
            flash('Working days must be between 1 and 31.', 'danger')
            return render_template('payroll/generate.html')

        emps = Employee.query.filter_by(status='active').all()
        generated = skipped = 0
        try:
            for emp in emps:
                existing = Payroll.query.filter_by(employee_id=emp.id, month=month, year=year).first()
                if existing:
                    skipped += 1
                    continue
                struct = SalaryStructure.query.filter_by(employee_id=emp.id, is_active=True).first()
                house_allow = struct.house_allowance if struct else 0
                med_allow = struct.medical_allowance if struct else 0
                trans_allow = struct.transport_allowance if struct else 0
                tax = struct.tax if struct else 0
                loan = struct.loan_deduction if struct else 0
                others = struct.other_deductions if struct else 0
                att_records = Attendance.query.filter_by(employee_id=emp.id).filter(
                    db.extract('month', Attendance.date) == month,
                    db.extract('year', Attendance.date) == year
                ).all()
                days_present = sum(1 for a in att_records if a.status == 'present')
                days_absent = sum(1 for a in att_records if a.status == 'absent')
                days_leave = sum(1 for a in att_records if a.status == 'leave')
                gross = emp.basic_salary + house_allow + med_allow + trans_allow
                absent_deduct = (emp.basic_salary / working_days) * days_absent if days_absent > 0 else 0
                total_deduct = tax + loan + others + absent_deduct
                net = max(0, gross - total_deduct)
                payroll = Payroll(
                    employee_id=emp.id, month=month, year=year,
                    basic_salary=emp.basic_salary,
                    house_allowance=house_allow, medical_allowance=med_allow,
                    transport_allowance=trans_allow,
                    gross_salary=round(gross, 2), tax=tax, loan_deduction=loan,
                    other_deductions=others, absent_deduction=round(absent_deduct, 2),
                    total_deductions=round(total_deduct, 2), net_salary=round(net, 2),
                    total_working_days=working_days, days_present=days_present,
                    days_absent=days_absent, days_leave=days_leave,
                    status='processed', generated_by=current_user.id
                )
                db.session.add(payroll)
                generated += 1
            db.session.commit()
            audit('GENERATE_PAYROLL', 'payroll', None, f'{month}/{year}: {generated} generated')
            flash(f'Payroll generated: {generated} processed, {skipped} skipped.', 'success')
            return redirect(url_for('payroll_list', month=month, year=year))
        except Exception as e:
            db.session.rollback()
            logger.error(f"Generate payroll error: {e}")
            flash('Error generating payroll.', 'danger')
    return render_template('payroll/generate.html')


@app.route('/payroll/view/<int:payroll_id>')
@login_required
def view_payroll(payroll_id):
    p = Payroll.query.get_or_404(payroll_id)
    if current_user.role == 'employee':
        emp = Employee.query.get(current_user.employee_id)
        if not emp or emp.id != p.employee_id:
            abort(403)
    elif current_user.role not in ['admin', 'payroll', 'hr']:
        abort(403)
    return render_template('payroll/view.html', payroll=p)


@app.route('/payroll/mark-paid/<int:payroll_id>', methods=['POST'])
@login_required
@roles_required('admin', 'payroll')
def mark_payroll_paid(payroll_id):
    p = Payroll.query.get_or_404(payroll_id)
    try:
        p.status = 'paid'
        db.session.commit()
        audit('MARK_PAID', 'payroll', payroll_id)
        flash('Payroll marked as paid.', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Error updating status.', 'danger')
    return redirect(url_for('view_payroll', payroll_id=payroll_id))

# ─── Payslip Generation ───────────────────────────────────────────────────────

@app.route('/payslip/generate/<int:payroll_id>')
@login_required
def generate_payslip(payroll_id):
    p = Payroll.query.get_or_404(payroll_id)
    if current_user.role == 'employee':
        emp = Employee.query.get(current_user.employee_id)
        if not emp or emp.id != p.employee_id:
            abort(403)
    elif current_user.role not in ['admin', 'payroll', 'hr']:
        abort(403)
    try:
        pdf_path = generate_payslip_pdf(p, app.config['PAYSLIP_DIR'])
        existing_slip = Payslip.query.filter_by(payroll_id=payroll_id).first()
        if existing_slip:
            existing_slip.pdf_path = pdf_path
        else:
            slip = Payslip(payroll_id=payroll_id, pdf_path=pdf_path)
            db.session.add(slip)
        db.session.commit()
        audit('DOWNLOAD_PAYSLIP', 'payslip', payroll_id)
        safe_code = re.sub(r'[^A-Za-z0-9_-]', '', p.employee.employee_code)
        return send_file(pdf_path, as_attachment=True,
                         download_name=f'payslip_{safe_code}_{p.year}_{p.month:02d}.pdf')
    except Exception as e:
        logger.error(f"Generate payslip error: {e}")
        flash('Error generating payslip.', 'danger')
        return redirect(url_for('view_payroll', payroll_id=payroll_id))

# ─── Reports ──────────────────────────────────────────────────────────────────

@app.route('/reports')
@login_required
@roles_required('admin', 'payroll', 'hr')
def reports():
    return render_template('reports/index.html')


@app.route('/reports/payroll-summary')
@login_required
@roles_required('admin', 'payroll')
def report_payroll_summary():
    month = validate_month(request.args.get('month', date.today().month)) or date.today().month
    year = validate_year(request.args.get('year', date.today().year)) or date.today().year
    payrolls = Payroll.query.filter_by(month=month, year=year).all()
    total_gross = sum(p.gross_salary for p in payrolls)
    total_deductions = sum(p.total_deductions for p in payrolls)
    total_net = sum(p.net_salary for p in payrolls)
    return render_template('reports/payroll_summary.html', payrolls=payrolls, month=month, year=year,
                           total_gross=total_gross, total_deductions=total_deductions, total_net=total_net)


@app.route('/reports/department-salary')
@login_required
@roles_required('admin', 'payroll')
def report_department_salary():
    month = validate_month(request.args.get('month', date.today().month)) or date.today().month
    year = validate_year(request.args.get('year', date.today().year)) or date.today().year
    depts = Department.query.all()
    dept_report = []
    for dept in depts:
        emp_ids = [e.id for e in dept.employees if e.status == 'active']
        payrolls = Payroll.query.filter(
            Payroll.employee_id.in_(emp_ids), Payroll.month == month, Payroll.year == year
        ).all() if emp_ids else []
        dept_report.append({
            'name': dept.name, 'emp_count': len(emp_ids),
            'total_gross': sum(p.gross_salary for p in payrolls),
            'total_net': sum(p.net_salary for p in payrolls),
            'payrolls': payrolls
        })
    return render_template('reports/department_salary.html', dept_report=dept_report, month=month, year=year)


@app.route('/reports/employee-history/<int:emp_id>')
@login_required
@roles_required('admin', 'payroll', 'hr')
def report_employee_history(emp_id):
    emp = Employee.query.get_or_404(emp_id)
    payrolls = Payroll.query.filter_by(employee_id=emp_id).order_by(
        Payroll.year.desc(), Payroll.month.desc()).all()
    return render_template('reports/employee_history.html', emp=emp, payrolls=payrolls)


@app.route('/reports/attendance')
@login_required
@roles_required('admin', 'hr')
def report_attendance():
    month = validate_month(request.args.get('month', date.today().month)) or date.today().month
    year = validate_year(request.args.get('year', date.today().year)) or date.today().year
    emps = Employee.query.filter_by(status='active').all()
    att_report = []
    for emp in emps:
        records = Attendance.query.filter_by(employee_id=emp.id).filter(
            db.extract('month', Attendance.date) == month,
            db.extract('year', Attendance.date) == year
        ).all()
        att_report.append({
            'emp': emp,
            'present': sum(1 for r in records if r.status == 'present'),
            'absent': sum(1 for r in records if r.status == 'absent'),
            'leave': sum(1 for r in records if r.status == 'leave'),
            'total': len(records)
        })
    return render_template('reports/attendance.html', att_report=att_report, month=month, year=year)

# ─── Employee Self-Service ────────────────────────────────────────────────────

@app.route('/self-service')
@login_required
@roles_required('employee')
def self_service():
    if not current_user.employee_id:
        abort(403)
    emp = Employee.query.get_or_404(current_user.employee_id)
    return render_template('self_service/profile.html', emp=emp)


@app.route('/self-service/payroll-history')
@login_required
@roles_required('employee')
def self_payroll_history():
    if not current_user.employee_id:
        abort(403)
    emp = Employee.query.get_or_404(current_user.employee_id)
    payrolls = Payroll.query.filter_by(employee_id=emp.id).order_by(
        Payroll.year.desc(), Payroll.month.desc()).all()
    return render_template('self_service/payroll_history.html', emp=emp, payrolls=payrolls)


@app.route('/self-service/attendance')
@login_required
@roles_required('employee')
def self_attendance():
    if not current_user.employee_id:
        abort(403)
    emp = Employee.query.get_or_404(current_user.employee_id)
    month = validate_month(request.args.get('month', date.today().month)) or date.today().month
    year = validate_year(request.args.get('year', date.today().year)) or date.today().year
    records = Attendance.query.filter_by(employee_id=emp.id).filter(
        db.extract('month', Attendance.date) == month,
        db.extract('year', Attendance.date) == year
    ).order_by(Attendance.date).all()
    return render_template('self_service/attendance.html', emp=emp, records=records,
                           month=month, year=year)

# ─── User Management ──────────────────────────────────────────────────────────

@app.route('/users')
@login_required
@roles_required('admin')
def users():
    page = request.args.get('page', 1, type=int)
    pagination = User.query.paginate(page=page, per_page=20, error_out=False)
    return render_template('users/index.html', users=pagination.items, pagination=pagination)


@app.route('/users/add', methods=['GET', 'POST'])
@login_required
@roles_required('admin')
def add_user():
    emps = Employee.query.filter_by(status='active').all()
    if request.method == 'POST':
        username = request.form.get('username', '').strip()[:80]
        password = request.form.get('password', '')
        role = request.form.get('role', '')
        emp_id = request.form.get('employee_id') or None

        errors = []
        if not username: errors.append('Username is required.')
        if len(password) < 8: errors.append('Password must be at least 8 characters.')
        if role not in ['admin', 'hr', 'payroll', 'employee']: errors.append('Invalid role.')
        if User.query.filter_by(username=username).first(): errors.append('Username already exists.')
        if emp_id and not emp_id.isdigit(): errors.append('Invalid employee.')

        if errors:
            for e in errors: flash(e, 'danger')
        else:
            try:
                user = User(username=username, role=role,
                            employee_id=int(emp_id) if emp_id else None)
                user.set_password(password)
                db.session.add(user)
                db.session.commit()
                audit('CREATE_USER', 'user', user.id, f'Created: {username}')
                flash('User created successfully.', 'success')
                return redirect(url_for('users'))
            except Exception as e:
                db.session.rollback()
                flash('Error creating user.', 'danger')
    return render_template('users/form.html', user=None, employees=emps)


@app.route('/users/toggle/<int:user_id>', methods=['POST'])
@login_required
@roles_required('admin')
def toggle_user(user_id):
    if user_id == current_user.id:
        flash('Cannot deactivate your own account.', 'danger')
        return redirect(url_for('users'))
    user = User.query.get_or_404(user_id)
    try:
        user.is_active = not user.is_active
        db.session.commit()
        audit('TOGGLE_USER', 'user', user_id, f'Active: {user.is_active}')
        flash(f'User {"activated" if user.is_active else "deactivated"}.', 'success')
    except Exception:
        db.session.rollback()
        flash('Error updating user.', 'danger')
    return redirect(url_for('users'))


@app.route('/audit-log')
@login_required
@roles_required('admin')
def audit_log():
    page = request.args.get('page', 1, type=int)
    logs = AuditLog.query.order_by(AuditLog.timestamp.desc()).paginate(page=page, per_page=50, error_out=False)
    return render_template('audit_log.html', logs=logs)

# ─── Error Handlers ───────────────────────────────────────────────────────────

@app.errorhandler(CSRFError)
def handle_csrf_error(e):
    flash('Session expired. Please try again.', 'warning')
    return redirect(url_for('login')), 400

@app.errorhandler(403)
def forbidden(e):
    return render_template('errors/403.html'), 403

@app.errorhandler(404)
def not_found(e):
    return render_template('errors/404.html'), 404

@app.errorhandler(429)
def rate_limited(e):
    return render_template('errors/429.html'), 429

@app.errorhandler(500)
def internal_error(e):
    db.session.rollback()
    return render_template('errors/500.html'), 500

# ─── Database Seeding ─────────────────────────────────────────────────────────

def seed_database():
    if User.query.count() > 0:
        return
    depts = [
        Department(name='Human Resources', description='HR and Recruitment'),
        Department(name='Information Technology', description='Software and IT'),
        Department(name='Finance', description='Accounting and Finance'),
        Department(name='Operations', description='Business Operations'),
        Department(name='Marketing', description='Marketing and Sales'),
    ]
    for d in depts:
        db.session.add(d)
    db.session.flush()

    admin = User(username='admin', role='admin')
    admin.set_password('Admin@2024!')
    db.session.add(admin)

    hr_user = User(username='hr_officer', role='hr')
    hr_user.set_password('HR@2024!Secure')
    db.session.add(hr_user)

    payroll_user = User(username='payroll_officer', role='payroll')
    payroll_user.set_password('Payroll@2024!')
    db.session.add(payroll_user)

    from datetime import date as d
    employees_data = [
        ('EMP001', 'Ahmed Hassan', '42101-1234567-1', 'ahmed@company.com', '0300-1234567',
         depts[1].id, 'Senior Developer', d(2022, 1, 15), 85000, 'PK36ALFA0000000012345678'),
        ('EMP002', 'Sara Khan', '42201-7654321-2', 'sara@company.com', '0301-7654321',
         depts[0].id, 'HR Manager', d(2021, 6, 1), 75000, 'PK36ALFA0000000087654321'),
        ('EMP003', 'Muhammad Ali', '35202-1111111-3', 'mali@company.com', '0302-1111111',
         depts[2].id, 'Accountant', d(2023, 3, 20), 60000, 'PK36ALFA0000000011111111'),
        ('EMP004', 'Fatima Malik', '61101-2222222-4', 'fatima@company.com', '0303-2222222',
         depts[3].id, 'Operations Lead', d(2020, 9, 10), 90000, 'PK36ALFA0000000022222222'),
        ('EMP005', 'Usman Sheikh', '54400-3333333-5', 'usman@company.com', '0304-3333333',
         depts[4].id, 'Marketing Manager', d(2021, 11, 5), 70000, 'PK36ALFA0000000033333333'),
    ]
    for ec, fn, cn, em, ph, did, des, jd, bs, ba in employees_data:
        emp = Employee(employee_code=ec, full_name=fn, cnic=cn, email=em, phone=ph,
                       department_id=did, designation=des, joining_date=jd,
                       basic_salary=bs, bank_account=ba, status='active')
        db.session.add(emp)
        db.session.flush()
        struct = SalaryStructure(
            employee_id=emp.id,
            house_allowance=bs * 0.2, medical_allowance=bs * 0.1,
            transport_allowance=bs * 0.05, tax=bs * 0.05,
            loan_deduction=0, other_deductions=0,
            effective_from=jd, is_active=True
        )
        db.session.add(struct)
        emp_user = User(username=ec.lower(), role='employee', employee_id=emp.id)
        emp_user.set_password(f'Emp@{ec}2024!')
        db.session.add(emp_user)
    db.session.commit()
    print("[OK] Database seeded.")

# ─── Run ──────────────────────────────────────────────────────────────────────

if __name__ == '__main__':
    with app.app_context():
        db.create_all()
        seed_database()
    debug_mode = os.getenv('DEBUG', 'True').lower() == 'true'
    host = os.getenv('HOST', '0.0.0.0')
    port = int(os.getenv('PORT', 5000))
    print(f"[START] PayrollPro running at http://{host}:{port}")
    app.run(debug=debug_mode, host=host, port=port)
