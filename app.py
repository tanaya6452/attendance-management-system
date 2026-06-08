from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from sqlalchemy import create_engine, Column, Integer, String, DateTime, Boolean
from sqlalchemy.orm import sessionmaker
import os, datetime, uuid, traceback, io, random, string, re
from PIL import Image
import numpy as np
try:
    import face_recognition  # deep-learning based (dlib) encodings
    FACE_RECO_AVAILABLE = True
except Exception:
    face_recognition = None
    FACE_RECO_AVAILABLE = False
from models import Base, User, Attendance, Role, Profile, Announcement, Complaint, PasswordActivityLog
import bcrypt
import jwt

JWT_SECRET = "super-secret-academic-key"
JWT_ALGORITHM = "HS256"

def hash_password(password):
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(password.encode('utf-8'), salt).decode('utf-8')

def check_password(hashed_password, password):
    if not hashed_password:
        return False
    if hashed_password.startswith('$2b$') or hashed_password.startswith('$2a$'):
        try:
            return bcrypt.checkpw(password.encode('utf-8'), hashed_password.encode('utf-8'))
        except Exception:
            return False
    else:
        return hashed_password == password

def generate_jwt(username, role, expires_in_minutes=15):
    payload = {
        'username': username,
        'role': role,
        'exp': datetime.datetime.utcnow() + datetime.timedelta(minutes=expires_in_minutes)
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)

def get_auth_user(req):
    token = req.headers.get('Authorization') or req.args.get('token')
    if not token:
        try:
            data = req.get_json(silent=True) or {}
            token = data.get('token')
        except Exception:
            token = None
    if not token:
        return None, "Missing authentication token"
    if token.startswith("Bearer "):
        token = token[7:]
    if not token.startswith("demo-"):
        try:
            payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
            return payload.get('username'), None
        except jwt.ExpiredSignatureError:
            return None, "Session expired due to inactivity. Please log in again."
        except jwt.InvalidTokenError:
            return None, "Invalid authentication token"
    else:
        username = token.replace('demo-', '', 1)
        return username, None

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ANNOUNCEMENT_IMAGE_FOLDER = os.path.join(BASE_DIR, 'announcement_images')
os.makedirs(ANNOUNCEMENT_IMAGE_FOLDER, exist_ok=True)


app = Flask(__name__)
CORS(app)

# DB setup
DB_PATH = os.path.join(BASE_DIR, 'database.db')
engine = create_engine(f"sqlite:///{DB_PATH}", echo=False)

SessionLocal = sessionmaker(bind=engine)


Base.metadata.create_all(engine)

# Database schema migrations for new security columns
def migrate_db():
    try:
        from sqlalchemy import inspect, text
        inspector = inspect(engine)
        
        # Migrating Users table
        columns = [c['name'] for c in inspector.get_columns('users')]
        columns_to_add = {
            'is_first_login': 'BOOLEAN DEFAULT 1',
            'password_last_changed': 'VARCHAR(100)',
            'failed_login_attempts': 'INTEGER DEFAULT 0',
            'locked_until': 'VARCHAR(100)',
            'is_locked': 'BOOLEAN DEFAULT 0',
            'force_password_change': 'BOOLEAN DEFAULT 0',
            'otp': 'VARCHAR(10)',
            'otp_expiry': 'VARCHAR(100)',
            'last_login_date': 'VARCHAR(100)',
            'reset_by_admin': 'VARCHAR(100)'
        }
        
        with engine.connect() as conn:
            for col_name, col_type in columns_to_add.items():
                if col_name not in columns:
                    try:
                        conn.execute(text(f"ALTER TABLE users ADD COLUMN {col_name} {col_type}"))
                        print(f"Migration: Added column '{col_name}' to 'users' table.")
                    except Exception as e:
                        print(f"Migration error for '{col_name}': {e}")
            conn.commit()

        # Migrating Profiles table
        profile_cols = [c['name'] for c in inspector.get_columns('profiles')]
        profile_cols_to_add = {
            'department': 'VARCHAR(100)',
            'class_name': 'VARCHAR(100)'
        }
        
        with engine.connect() as conn:
            for col_name, col_type in profile_cols_to_add.items():
                if col_name not in profile_cols:
                    try:
                        conn.execute(text(f"ALTER TABLE profiles ADD COLUMN {col_name} {col_type}"))
                        print(f"Migration: Added column '{col_name}' to 'profiles' table.")
                    except Exception as e:
                        print(f"Migration error for '{col_name}' in profiles: {e}")
            conn.commit()

        # Update admin user to not require first-login setup and hash its password if plaintext
        db = SessionLocal()
        try:
            admin = db.query(User).filter_by(username='admin').first()
            if admin:
                admin.is_first_login = False
                if admin.password == 'admin123':
                    admin.password = hash_password('admin123')
                db.commit()
        except Exception as e:
            print("Admin migration check error:", e)
        finally:
            db.close()
    except Exception as e:
        print("Migration error:", e)

migrate_db()

# Seed users
def seed():
    db = SessionLocal()
    try:
        # Add roles if they don't exist
        roles = ['Student', 'Teacher', 'Admin']
        for role_name in roles:
            if not db.query(Role).filter_by(role_name=role_name).first():
                db.add(Role(role_name=role_name))
        db.flush()  # Ensure roles are available

        # Get the Admin role
        admin_role = db.query(Role).filter_by(role_name='Admin').first()
        if not admin_role:
            db.commit()
            admin_role = db.query(Role).filter_by(role_name='Admin').first()

        # Add admin user and profile if not exists
        if not db.query(User).filter_by(username='admin').first():
            admin_user = User(username='admin', password=hash_password('admin123'), is_first_login=False)
            db.add(admin_user)
            db.flush()  # Get user_id before committing

            admin_profile = Profile(
                user_id=admin_user.user_id,
                role_id=admin_role.role_id,
                first_name='Admin',
                last_name='User',
                email_id='admin@example.com'
            )
            db.add(admin_profile)
            db.commit()
        else:
            db.commit()
    except Exception as e:
        db.rollback()
        print('Seed error:', e)
    finally:
        db.close()
seed()

@app.route('/api/complaint-recipients', methods=['GET'])
def get_complaint_recipients():
    db = SessionLocal()
    try:
        teacher_role = db.query(Role).filter_by(role_name='Teacher').first()
        admin_role = db.query(Role).filter_by(role_name='Admin').first()
        recipients = []
        if teacher_role:
            teacher_profiles = db.query(Profile).filter_by(role_id=teacher_role.role_id).all()
            for profile in teacher_profiles:
                user = db.query(User).filter_by(user_id=profile.user_id).first()
                if user:
                    recipients.append({'user_id': user.user_id, 'name': f'{profile.first_name} {profile.last_name} (Teacher)'})
        if admin_role:
            admin_profiles = db.query(Profile).filter_by(role_id=admin_role.role_id).all()
            for profile in admin_profiles:
                user = db.query(User).filter_by(user_id=profile.user_id).first()
                if user:
                    recipients.append({'user_id': user.user_id, 'name': f'{profile.first_name} {profile.last_name} (Admin)'})
        return jsonify({'ok': True, 'recipients': recipients})
    except Exception as e:
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()

# Helper to check password complexity
def check_password_complexity(password):
    if len(password) < 8:
        return False, "Password must be at least 8 characters long."
    if not re.search(r"[a-z]", password):
        return False, "Password must contain at least one lowercase letter."
    if not re.search(r"[A-Z]", password):
        return False, "Password must contain at least one uppercase letter."
    if not re.search(r"\d", password):
        return False, "Password must contain at least one number."
    return True, ""

# API to change password for a user
@app.route('/auth/change-password', methods=['POST'])
def change_password():
    data = request.get_json() or {}
    old_password = data.get('old_password')
    new_password = data.get('new_password')
    if not old_password or not new_password:
        return jsonify({'ok': False, 'msg': 'old_password and new_password are required'}), 400
    
    acting_username, err = get_auth_user(request)
    if err:
        return jsonify({'ok': False, 'msg': err}), 401

    is_ok, strength_msg = check_password_complexity(new_password)
    if not is_ok:
        return jsonify({'ok': False, 'msg': strength_msg}), 400

    db = SessionLocal()
    try:
        user = db.query(User).filter_by(username=acting_username).first()
        if not user:
            return jsonify({'ok': False, 'msg': 'User not found'}), 404
        if not check_password(user.password, old_password):
            return jsonify({'ok': False, 'msg': 'Old password is incorrect'}), 400
        
        user.password = hash_password(new_password)
        user.password_last_changed = datetime.datetime.utcnow().isoformat()
        user.is_first_login = False
        user.force_password_change = False
        db.commit()
        return jsonify({'ok': True, 'msg': 'Password changed successfully'})
    except Exception as e:
        db.rollback()
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()

# API for first-time login setup
@app.route('/auth/first-login-setup', methods=['POST'])
def first_login_setup():
    data = request.get_json() or {}
    username = data.get('username')
    temp_password = data.get('temp_password') or data.get('old_password')
    new_password = data.get('new_password')
    
    if not username or not temp_password or not new_password:
        return jsonify({'ok': False, 'msg': 'username, current password, and new password are required'}), 400
        
    is_ok, strength_msg = check_password_complexity(new_password)
    if not is_ok:
        return jsonify({'ok': False, 'msg': strength_msg}), 400
        
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(username=username).first()
        if not user:
            return jsonify({'ok': False, 'msg': 'User not found'}), 404
            
        # Check lock status
        if user.locked_until:
            try:
                locked_time = datetime.datetime.fromisoformat(user.locked_until)
                if datetime.datetime.utcnow() < locked_time:
                    remaining = int((locked_time - datetime.datetime.utcnow()).total_seconds())
                    remaining_mins = max(1, remaining // 60)
                    return jsonify({'ok': False, 'msg': f'Account is locked. Try again in {remaining_mins} minutes.'}), 403
                else:
                    user.is_locked = False
                    user.locked_until = None
                    user.failed_login_attempts = 0
            except Exception:
                pass
                
        if not check_password(user.password, temp_password):
            user.failed_login_attempts += 1
            if user.failed_login_attempts >= 5:
                user.is_locked = True
                user.locked_until = (datetime.datetime.utcnow() + datetime.timedelta(minutes=15)).isoformat()
                db.commit()
                return jsonify({'ok': False, 'msg': 'Account locked due to 5 failed attempts. Try again in 15 minutes.'}), 403
            db.commit()
            return jsonify({'ok': False, 'msg': f'Current password is incorrect. {5 - user.failed_login_attempts} attempts remaining.'}), 400
            
        # Update user password
        user.password = hash_password(new_password)
        user.password_last_changed = datetime.datetime.utcnow().isoformat()
        user.is_first_login = False
        user.force_password_change = False
        user.failed_login_attempts = 0
        user.is_locked = False
        user.locked_until = None
        db.commit()
        
        # Log them in and return JWT token
        profile = db.query(Profile).filter_by(user_id=user.user_id).first()
        role = db.query(Role).filter_by(role_id=profile.role_id).first() if profile else None
        role_name = role.role_name if role else None
        token = generate_jwt(user.username, role_name)
        
        return jsonify({
            'ok': True,
            'msg': 'Password setup successfully. You are now logged in.',
            'token': token,
            'username': user.username,
            'role': role_name
        })
    except Exception as e:
        db.rollback()
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()

# API to initiate forgot password (verify email/id and send OTP)
@app.route('/auth/forgot-password/verify', methods=['POST'])
def forgot_password_verify():
    data = request.get_json() or {}
    email_id = data.get('email_id')
    user_identifier = data.get('username') or data.get('student_id') or data.get('username_or_id')
    
    if not email_id or not user_identifier:
        return jsonify({'ok': False, 'msg': 'Email and User/Student ID are required'}), 400
        
    db = SessionLocal()
    try:
        # Check if email exists in profile
        profile = db.query(Profile).filter_by(email_id=email_id).first()
        if not profile:
            return jsonify({'ok': False, 'msg': 'No profile found with this email ID.'}), 404
            
        user = db.query(User).filter_by(user_id=profile.user_id).first()
        if not user:
            return jsonify({'ok': False, 'msg': 'User not found for this profile.'}), 404
            
        # Verify that the identifier matches either the username or the profile_id (Student ID)
        identifier_match = False
        if user.username == user_identifier:
            identifier_match = True
        else:
            try:
                if profile.profile_id == int(user_identifier):
                    identifier_match = True
            except ValueError:
                pass
                
        if not identifier_match:
            return jsonify({'ok': False, 'msg': 'Email and User ID combination does not match.'}), 400
            
        # Generate OTP
        otp = ''.join(random.choices(string.digits, k=6))
        user.otp = otp
        user.otp_expiry = (datetime.datetime.utcnow() + datetime.timedelta(minutes=10)).isoformat()
        db.commit()
        
        # Print OTP to terminal for logging
        print(f"--------------------------------------------------")
        print(f"OTP Verification for: {user.username} ({email_id})")
        print(f"6-digit Security OTP code: {otp}")
        print(f"--------------------------------------------------")
        
        # Return debug_otp for testing, plus ok
        return jsonify({
            'ok': True,
            'msg': 'OTP verification code generated. Please check console/logs.',
            'debug_otp': otp
        })
    except Exception as e:
        db.rollback()
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()

# API to reset password using OTP
@app.route('/auth/forgot-password/reset', methods=['POST'])
def forgot_password_reset():
    data = request.get_json() or {}
    email_id = data.get('email_id')
    otp = data.get('otp')
    new_password = data.get('new_password')
    
    if not email_id or not otp or not new_password:
        return jsonify({'ok': False, 'msg': 'Email, OTP, and new password are required'}), 400
        
    is_ok, strength_msg = check_password_complexity(new_password)
    if not is_ok:
        return jsonify({'ok': False, 'msg': strength_msg}), 400
        
    db = SessionLocal()
    try:
        profile = db.query(Profile).filter_by(email_id=email_id).first()
        if not profile:
            return jsonify({'ok': False, 'msg': 'No profile found with this email ID.'}), 404
            
        user = db.query(User).filter_by(user_id=profile.user_id).first()
        if not user:
            return jsonify({'ok': False, 'msg': 'User not found.'}), 404
            
        if not user.otp or user.otp != otp:
            return jsonify({'ok': False, 'msg': 'Invalid OTP.'}), 400
            
        # Verify expiry
        if user.otp_expiry:
            try:
                expiry_time = datetime.datetime.fromisoformat(user.otp_expiry)
                if datetime.datetime.utcnow() > expiry_time:
                    return jsonify({'ok': False, 'msg': 'OTP has expired.'}), 400
            except Exception:
                return jsonify({'ok': False, 'msg': 'OTP validation error.'}), 400
        else:
            return jsonify({'ok': False, 'msg': 'OTP validation error.'}), 400
            
        # Update user password
        user.password = hash_password(new_password)
        user.password_last_changed = datetime.datetime.utcnow().isoformat()
        user.is_first_login = False
        user.force_password_change = False
        user.otp = None
        user.otp_expiry = None
        user.failed_login_attempts = 0
        user.is_locked = False
        user.locked_until = None
        db.commit()
        
        return jsonify({'ok': True, 'msg': 'Password reset successfully. You can now log in.'})
    except Exception as e:
        db.rollback()
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()

# API to fetch active user profile settings
@app.route('/api/profile-settings', methods=['GET'])
def profile_settings():
    acting_username, err = get_auth_user(request)
    if err:
        return jsonify({'ok': False, 'msg': err}), 401
        
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(username=acting_username).first()
        if not user:
            return jsonify({'ok': False, 'msg': 'User not found'}), 404
            
        profile = db.query(Profile).filter_by(user_id=user.user_id).first()
        if not profile:
            return jsonify({'ok': False, 'msg': 'Profile not found'}), 404
            
        role = db.query(Role).filter_by(role_id=profile.role_id).first()
        role_name = role.role_name if role else 'Unknown'
        
        return jsonify({
            'ok': True,
            'profile': {
                'username': user.username,
                'first_name': profile.first_name,
                'last_name': profile.last_name,
                'email_id': profile.email_id,
                'role': role_name,
                'profile_id': profile.profile_id,
                'password_last_changed': user.password_last_changed
            }
        })
    except Exception as e:
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()

# API to get active login activity / sessions (Mocked for features requirement)
@app.route('/api/login-activity', methods=['GET', 'POST'])
def login_activity():
    acting_username, err = get_auth_user(request)
    if err:
        return jsonify({'ok': False, 'msg': err}), 401
        
    if request.method == 'POST':
        # Logout all other devices
        return jsonify({'ok': True, 'msg': 'Successfully terminated all other active sessions.'})
        
    # GET: return mock session activities
    sessions = [
        {
            'id': 1,
            'ip': '127.0.0.1',
            'device': 'Chrome on Windows (Current Session)',
            'time': 'Active now'
        },
        {
            'id': 2,
            'ip': '192.168.1.45',
            'device': 'Safari on iPhone',
            'time': '2 hours ago'
        },
        {
            'id': 3,
            'ip': '10.0.2.15',
            'device': 'Firefox on Linux',
            'time': '3 days ago'
        }
    ]
    return jsonify({'ok': True, 'sessions': sessions})

# API to delete attendance records for a student by username and date interval (Admin/Teacher only)
@app.route('/admin/delete-attendance-records', methods=['POST'])
def delete_attendance_records():
    data = request.get_json() or {}
    username = data.get('username')
    start_date = data.get('start_date')  # 'YYYY-MM-DD'
    end_date = data.get('end_date')      # 'YYYY-MM-DD'
    
    acting_username, err = get_auth_user(request)
    if err:
        return jsonify({'ok': False, 'msg': err}), 401

    if not username or not start_date or not end_date:
        return jsonify({'ok': False, 'msg': 'username, start_date, and end_date are required'}), 400
    try:
        start_dt = datetime.datetime.strptime(start_date, '%Y-%m-%d').date()
        end_dt = datetime.datetime.strptime(end_date, '%Y-%m-%d').date()
    except Exception:
        return jsonify({'ok': False, 'msg': 'Invalid date format. Use YYYY-MM-DD'}), 400
    db = SessionLocal()
    try:
        acting_user = db.query(User).filter_by(username=acting_username).first()
        if not acting_user:
            return jsonify({'ok': False, 'msg': 'Invalid user for token'}), 401
        acting_profile = db.query(Profile).filter_by(user_id=acting_user.user_id).first()
        acting_role = db.query(Role).filter_by(role_id=acting_profile.role_id).first() if acting_profile else None
        if not acting_role or acting_role.role_name not in ('Teacher', 'Admin'):
            return jsonify({'ok': False, 'msg': 'Only Teacher or Admin can delete attendance records'}), 403
        user = db.query(User).filter_by(username=username).first()
        if not user:
            return jsonify({'ok': False, 'msg': 'User not found'}), 404
        profile = db.query(Profile).filter_by(user_id=user.user_id).first()
        if not profile:
            return jsonify({'ok': False, 'msg': 'Profile not found'}), 404
        records = db.query(Attendance).filter(
            Attendance.student_id == profile.profile_id,
            Attendance.attendance_date >= start_dt,
            Attendance.attendance_date <= end_dt
        ).all()
        count = 0
        for r in records:
            db.delete(r)
            count += 1
        db.commit()
        return jsonify({'ok': True, 'msg': f'Deleted {count} attendance records for {username} between {start_date} and {end_date}.'})
    except Exception as e:
        db.rollback()
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()

# API to delete a student (Admin/Teacher only)
@app.route('/admin/delete-student/<username>', methods=['DELETE'])
def delete_student(username):
    acting_username, err = get_auth_user(request)
    if err:
        return jsonify({'ok': False, 'msg': err}), 401
    db = SessionLocal()
    try:
        acting_user = db.query(User).filter_by(username=acting_username).first()
        if not acting_user:
            return jsonify({'ok': False, 'msg': 'Invalid user for token'}), 401
        acting_profile = db.query(Profile).filter_by(user_id=acting_user.user_id).first()
        acting_role = db.query(Role).filter_by(role_id=acting_profile.role_id).first() if acting_profile else None
        if not acting_role or acting_role.role_name not in ('Teacher', 'Admin'):
            return jsonify({'ok': False, 'msg': 'Only Teacher or Admin can delete students'}), 403
        # Find the user and profile for the student
        user = db.query(User).filter_by(username=username).first()
        if not user:
            return jsonify({'ok': False, 'msg': 'Student user not found'}), 404
        profile = db.query(Profile).filter_by(user_id=user.user_id).first()
        if not profile:
            return jsonify({'ok': False, 'msg': 'Student profile not found'}), 404
        # Check if the profile is actually a student
        student_role = db.query(Role).filter_by(role_name='Student').first()
        if not student_role or profile.role_id != student_role.role_id:
            return jsonify({'ok': False, 'msg': 'User is not a student'}), 400
        # First, delete attendance records for this student (if any)
        attendance_records = db.query(Attendance).filter_by(student_id=profile.profile_id).all()
        for record in attendance_records:
            db.delete(record)
        db.flush()
        # Then delete profile and user
        db.delete(profile)
        db.delete(user)
        db.commit()
        # Optionally, delete FaceID directory
        user_dir = os.path.join(UPLOAD_FOLDER, username)
        if os.path.isdir(user_dir):
            try:
                import shutil
                shutil.rmtree(user_dir)
            except Exception as e:
                print(f"Error deleting FaceID directory {user_dir}: {e}")
        return jsonify({'ok': True, 'msg': f'Student {username} deleted successfully'})
    except Exception as e:
        db.rollback()
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()

# API for students to submit complaints
@app.route('/student/submit-complaint', methods=['POST'])
def submit_complaint():
    data = request.get_json() or {}
    acting_username, err = get_auth_user(request)
    if err:
        return jsonify({'ok': False, 'msg': err}), 401
    db = SessionLocal()
    try:
        acting_user = db.query(User).filter_by(username=acting_username).first()
        if not acting_user:
            return jsonify({'ok': False, 'msg': 'Invalid user for token'}), 401
        acting_profile = db.query(Profile).filter_by(user_id=acting_user.user_id).first()
        acting_role = db.query(Role).filter_by(role_id=acting_profile.role_id).first() if acting_profile else None
        if not acting_role or acting_role.role_name != 'Student':
            return jsonify({'ok': False, 'msg': 'Only students can submit complaints'}), 403
        title = data.get('title')
        description = data.get('description')
        recipient_id = data.get('recipient_id')
        if not title or not description or not recipient_id:
            return jsonify({'ok': False, 'msg': 'Title, description, and recipient are required'}), 400
        # Verify recipient is a Teacher or Admin
        recipient_user = db.query(User).filter_by(user_id=recipient_id).first()
        if not recipient_user:
            return jsonify({'ok': False, 'msg': 'Recipient not found'}), 404
        recipient_profile = db.query(Profile).filter_by(user_id=recipient_user.user_id).first()
        recipient_role = db.query(Role).filter_by(role_id=recipient_profile.role_id).first() if recipient_profile else None
        if not recipient_role or recipient_role.role_name not in ('Teacher', 'Admin'):
            return jsonify({'ok': False, 'msg': 'Recipient must be a Teacher or Admin'}), 400
        from datetime import date
        complaint = Complaint(
            student_id=acting_profile.profile_id,
            recipient_id=recipient_id,
            title=title,
            description=description,
            status='Open',
            created_at=date.today()
        )
        db.add(complaint)
        db.commit()
        return jsonify({'ok': True, 'msg': 'Complaint submitted successfully'})
    except Exception as e:
        db.rollback()
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()

# API to get usernames of all students
@app.route('/admin/get-all-student-usernames', methods=['GET'])
def get_all_student_usernames():
    # Token can be sent in header or as query param
    token = request.headers.get('Authorization') or request.args.get('token')
    if not token or not token.startswith('demo-'):
        return jsonify({'ok': False, 'msg': 'Missing or invalid token'}), 401
    acting_username = request.headers.get('username')
    db = SessionLocal()
    try:
        acting_user = db.query(User).filter_by(username=acting_username).first()
        if not acting_user:
            return jsonify({'ok': False, 'msg': 'Invalid user for token'}), 401
        acting_profile = db.query(Profile).filter_by(user_id=acting_user.user_id).first()
        acting_role = db.query(Role).filter_by(role_id=acting_profile.role_id).first() if acting_profile else None
        if not acting_role or acting_role.role_name not in ('Teacher', 'Admin'):
            return jsonify({'ok': False, 'msg': 'Only Teacher or Admin can access student usernames'}), 403
        # Get Student role
        student_role = db.query(Role).filter_by(role_name='Student').first()
        if not student_role:
            return jsonify({'ok': False, 'msg': 'Student role not found'}), 500
        # Get all student profiles
        student_profiles = db.query(Profile).filter_by(role_id=student_role.role_id).all()
        usernames = []
        for profile in student_profiles:
            user = db.query(User).filter_by(user_id=profile.user_id).first()
            if user:
                usernames.append(user.username)
        return jsonify({'ok': True, 'usernames': usernames})
    except Exception as e:
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()

# API to get all complaints (Admin only)
@app.route('/admin/complaint-list', methods=['GET'])
def complaint_list():
    acting_username, err = get_auth_user(request)
    if err:
        return jsonify({'ok': False, 'msg': err}), 401
    db = SessionLocal()
    try:
        acting_user = db.query(User).filter_by(username=acting_username).first()
        if not acting_user:
            return jsonify({'ok': False, 'msg': 'Invalid user for token'}), 401
        acting_profile = db.query(Profile).filter_by(user_id=acting_user.user_id).first()
        acting_role = db.query(Role).filter_by(role_id=acting_profile.role_id).first() if acting_profile else None
        if not acting_role or acting_role.role_name != 'Admin':
            return jsonify({'ok': False, 'msg': 'Only Admin can access complaint list'}), 403
        complaints = db.query(Complaint).order_by(Complaint.created_at.desc()).all()
        result = []
        for c in complaints:
            student = db.query(Profile).filter_by(profile_id=c.student_id).first()
            user = db.query(User).filter_by(user_id=student.user_id).first() if student else None
            result.append({
                'complaint_id': c.complaint_id,
                'student_username': user.username if user else None,
                'title': c.title,
                'description': c.description,
                'status': c.status,
                'created_at': c.created_at.isoformat()
            })
        return jsonify({'ok': True, 'complaints': result})
    except Exception as e:
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()

# API to add a new teacher (Admin only)
@app.route('/admin/add-teacher', methods=['POST'])
def add_teacher():
    data = request.get_json() or {}
    username = data.get('username')
    password = data.get('password')
    first_name = data.get('first_name')
    last_name = data.get('last_name')
    email_id = data.get('email_id')
    department = data.get('department')

    acting_username, err = get_auth_user(request)
    if err:
        return jsonify({'ok': False, 'msg': err}), 401

    db = SessionLocal()
    try:
        acting_user = db.query(User).filter_by(username=acting_username).first()
        if not acting_user:
            return jsonify({'ok': False, 'msg': 'Invalid user for token'}), 401
        acting_profile = db.query(Profile).filter_by(user_id=acting_user.user_id).first()
        acting_role = db.query(Role).filter_by(role_id=acting_profile.role_id).first() if acting_profile else None
        if not acting_role or acting_role.role_name != 'Admin':
            return jsonify({'ok': False, 'msg': 'Only Admin can add teachers'}), 403
        if not all([username, password, first_name, last_name, email_id]):
            return jsonify({'ok': False, 'msg': 'All fields are required'}), 400
        # Check if username or email already exists
        if db.query(User).filter_by(username=username).first():
            return jsonify({'ok': False, 'msg': 'Username already exists'}), 400
        if db.query(Profile).filter_by(email_id=email_id).first():
            return jsonify({'ok': False, 'msg': 'Email already exists'}), 400
        # Get Teacher role
        teacher_role = db.query(Role).filter_by(role_name='Teacher').first()
        if not teacher_role:
            return jsonify({'ok': False, 'msg': 'Teacher role not found'}), 500
        # Create user first (hashed password)
        user = User(username=username, password=hash_password(password))
        db.add(user)
        db.flush()  # get user_id after insert
        # Now create profile for the user
        profile = Profile(
            user_id=user.user_id,
            role_id=teacher_role.role_id,
            first_name=first_name,
            last_name=last_name,
            email_id=email_id,
            department=department
        )
        db.add(profile)
        db.commit()
        return jsonify({'ok': True, 'msg': 'Teacher added successfully', 'username': username, 'password': password})
    except Exception as e:
        db.rollback()
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()

# API to delete a teacher (Admin only)
@app.route('/admin/delete-teacher/<username>', methods=['DELETE'])
def delete_teacher(username):
    acting_username, err = get_auth_user(request)
    if err:
        return jsonify({'ok': False, 'msg': err}), 401

    db = SessionLocal()
    try:
        acting_user = db.query(User).filter_by(username=acting_username).first()
        if not acting_user:
            return jsonify({'ok': False, 'msg': 'Invalid user for token'}), 401
        acting_profile = db.query(Profile).filter_by(user_id=acting_user.user_id).first()
        acting_role = db.query(Role).filter_by(role_id=acting_profile.role_id).first() if acting_profile else None
        if not acting_role or acting_role.role_name != 'Admin':
            return jsonify({'ok': False, 'msg': 'Only Admin can delete teachers'}), 403
        # Find the user and profile for the teacher
        user = db.query(User).filter_by(username=username).first()
        if not user:
            return jsonify({'ok': False, 'msg': 'Teacher user not found'}), 404
        profile = db.query(Profile).filter_by(user_id=user.user_id).first()
        if not profile:
            return jsonify({'ok': False, 'msg': 'Teacher profile not found'}), 404
        # Check if the profile is actually a teacher
        teacher_role = db.query(Role).filter_by(role_name='Teacher').first()
        if not teacher_role or profile.role_id != teacher_role.role_id:
            return jsonify({'ok': False, 'msg': 'User is not a teacher'}), 400
        # Delete profile and user
        db.delete(profile)
        db.delete(user)
        db.commit()
        return jsonify({'ok': True, 'msg': f'Teacher {username} deleted successfully'})
    except Exception as e:
        db.rollback()
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()


# API to mark student attendance manually (admin/teacher only); supports Present/Absent
@app.route('/admin/mark-attendance-manual', methods=['POST'])
def mark_attendance_manual():
    data = request.get_json() or {}
    usernames = data.get('usernames')  # List of usernames
    date_str = data.get('date')  # Expected format: 'YYYY-MM-DD'
    status = data.get('status', 'Present')  # 'Present' or 'Absent' or 'Leave'
    
    acting_username, err = get_auth_user(request)
    if err:
        return jsonify({'ok': False, 'msg': err}), 401
    db = SessionLocal()
    try:
        acting_user = db.query(User).filter_by(username=acting_username).first()
        if not acting_user:
            return jsonify({'ok': False, 'msg': 'Invalid user for token'}), 401
        acting_profile = db.query(Profile).filter_by(user_id=acting_user.user_id).first()
        acting_role = db.query(Role).filter_by(role_id=acting_profile.role_id).first() if acting_profile else None
        if not acting_role or acting_role.role_name not in ('Teacher', 'Admin'):
            return jsonify({'ok': False, 'msg': 'Only Teacher or Admin can mark attendance manually'}), 403
        if not usernames or not isinstance(usernames, list) or not date_str:
            return jsonify({'ok': False, 'msg': 'usernames (list) and date are required'}), 400
        if status not in ('Present', 'Absent', 'Leave'):
            return jsonify({'ok': False, 'msg': 'status must be one of Present, Absent, Leave'}), 400
        try:
            mark_date = datetime.datetime.strptime(date_str, '%Y-%m-%d').date()
        except Exception:
            return jsonify({'ok': False, 'msg': 'Invalid date format. Use YYYY-MM-DD'}), 400
        results = []
        for username in usernames:
            # Get the user and profile for the username
            user = db.query(User).filter_by(username=username).first()
            if not user:
                results.append({'username': username, 'msg': 'User not found'})
                continue
            profile = db.query(Profile).filter_by(user_id=user.user_id).first()
            if not profile:
                results.append({'username': username, 'msg': 'Profile not found'})
                continue

            already_marked = db.query(Attendance).filter(
                Attendance.student_id == profile.profile_id,
                Attendance.attendance_date == mark_date
            ).first()
            if already_marked:
                # Update existing record's status to requested status to avoid duplicates
                already_marked.status = status
                results.append({'username': username, 'msg': f'Updated to {status}'})
            else:
                att = Attendance(
                    student_id=profile.profile_id,
                    attendance_date=mark_date,
                    status=status
                )
                db.add(att)
                results.append({'username': username, 'msg': f'Marked {status.lower()}'})
        db.commit()
        return jsonify({'ok': True, 'results': results})
    except Exception as e:
        db.rollback()
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()


# API to bulk mark Absent for a list of usernames on a date (admin/teacher)
@app.route('/admin/mark-attendance-bulk-absent', methods=['POST'])
def mark_attendance_bulk_absent():
    data = request.get_json() or {}
    usernames = data.get('usernames')  # List of usernames
    date_str = data.get('date')  # 'YYYY-MM-DD'
    acting_username, err = get_auth_user(request)
    if err:
        return jsonify({'ok': False, 'msg': err}), 401
    db = SessionLocal()
    try:
        acting_user = db.query(User).filter_by(username=acting_username).first()
        if not acting_user:
            return jsonify({'ok': False, 'msg': 'Invalid user for token'}), 401
        acting_profile = db.query(Profile).filter_by(user_id=acting_user.user_id).first()
        acting_role = db.query(Role).filter_by(role_id=acting_profile.role_id).first() if acting_profile else None
        if not acting_role or acting_role.role_name not in ('Teacher', 'Admin'):
            return jsonify({'ok': False, 'msg': 'Only Teacher or Admin can mark attendance'}), 403
        if not usernames or not isinstance(usernames, list) or not date_str:
            return jsonify({'ok': False, 'msg': 'usernames (list) and date are required'}), 400
        try:
            mark_date = datetime.datetime.strptime(date_str, '%Y-%m-%d').date()
        except Exception:
            return jsonify({'ok': False, 'msg': 'Invalid date format. Use YYYY-MM-DD'}), 400
        results = []
        for username in usernames:
            user = db.query(User).filter_by(username=username).first()
            if not user:
                results.append({'username': username, 'msg': 'User not found'})
                continue
            profile = db.query(Profile).filter_by(user_id=user.user_id).first()
            if not profile:
                results.append({'username': username, 'msg': 'Profile not found'})
                continue
            record = db.query(Attendance).filter(
                Attendance.student_id == profile.profile_id,
                Attendance.attendance_date == mark_date
            ).first()
            if record:
                record.status = 'Absent'
                results.append({'username': username, 'msg': 'Updated to Absent'})
            else:
                db.add(Attendance(student_id=profile.profile_id, attendance_date=mark_date, status='Absent'))
                results.append({'username': username, 'msg': 'Marked absent'})
        db.commit()
        return jsonify({'ok': True, 'results': results})
    except Exception as e:
        db.rollback()
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()


# API to get username by email
@app.route('/admin/get-username-by-email/<email>', methods=['GET'])
def get_username_by_email(email):
    db = SessionLocal()
    try:
        profile = db.query(Profile).filter_by(email_id=email).first()
        if not profile:
            return jsonify({'ok': False, 'msg': 'No user found for this email'}), 404
        user = db.query(User).filter_by(user_id=profile.user_id).first()
        if not user:
            return jsonify({'ok': False, 'msg': 'No user found for this email'}), 404
        return jsonify({'ok': True, 'username': user.username})
    except Exception as e:
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()

# Serve announcement images
@app.route('/announcement_images/<filename>')
def serve_announcement_image(filename):
    return send_from_directory(ANNOUNCEMENT_IMAGE_FOLDER, filename)

# API to get all announcements
@app.route('/admin/get-announcements', methods=['GET'])
def get_announcements():
    db = SessionLocal()
    try:
        announcements = db.query(Announcement).order_by(Announcement.id.desc()).all()
        result = []
        for ann in announcements:
            images = []
            if ann.images:
                for fname in ann.images.split(','):
                    only_fname = os.path.basename(fname.lstrip('/\\'))
                    images.append(f"/announcement_images/{only_fname}")
            result.append({
                'id': ann.id,
                'title': ann.title,
                'description': ann.description,
                'images': images
            })
        return jsonify({'ok': True, 'announcements': result})
    except Exception as e:
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()


# API to get student list (admin/teacher only, with face ID check)
@app.route('/admin/get-student-list', methods=['GET'])
def get_student_list():
    acting_username, err = get_auth_user(request)
    if err:
        return jsonify({'ok': False, 'msg': err}), 401
    db = SessionLocal()
    try:
        acting_user = db.query(User).filter_by(username=acting_username).first()
        if not acting_user:
            return jsonify({'ok': False, 'msg': 'Invalid user for token'}), 401
        acting_profile = db.query(Profile).filter_by(user_id=acting_user.user_id).first()
        acting_role = db.query(Role).filter_by(role_id=acting_profile.role_id).first() if acting_profile else None
        if not acting_role or acting_role.role_name not in ('Teacher', 'Admin'):
            return jsonify({'ok': False, 'msg': 'Only Teacher or Admin can access student list'}), 403
        # Get Student role
        student_role = db.query(Role).filter_by(role_name='Student').first()
        if not student_role:
            return jsonify({'ok': False, 'msg': 'Student role not found'}), 500
        # Get all students
        students = db.query(Profile).filter_by(role_id=student_role.role_id).all()
        result = []
        for student in students:
            user = db.query(User).filter_by(user_id=student.user_id).first()
            username = user.username if user else None
            # Check if face ID (directory) exists
            has_face_id = False
            face_msg = 'Face ID not added'
            if username:
                user_dir = os.path.join(UPLOAD_FOLDER, username)
                if os.path.isdir(user_dir) and len(os.listdir(user_dir)) > 0:
                    has_face_id = True
                    face_msg = 'Face ID added'
            result.append({
                'profile_id': student.profile_id,
                'username': username,
                'first_name': student.first_name,
                'last_name': student.last_name,
                'email_id': student.email_id,
                'has_face_id': has_face_id,
                'face_msg': face_msg
            })
        return jsonify({'ok': True, 'students': result})
    except Exception as e:
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()

# API to get teacher list (admin only)
@app.route('/admin/get-teacher-list', methods=['GET'])
def get_teacher_list():
    acting_username, err = get_auth_user(request)
    if err:
        return jsonify({'ok': False, 'msg': err}), 401
    db = SessionLocal()
    try:
        acting_user = db.query(User).filter_by(username=acting_username).first()
        if not acting_user:
            return jsonify({'ok': False, 'msg': 'Invalid user for token'}), 401
        acting_profile = db.query(Profile).filter_by(user_id=acting_user.user_id).first()
        acting_role = db.query(Role).filter_by(role_id=acting_profile.role_id).first() if acting_profile else None
        if not acting_role or acting_role.role_name != 'Admin':
            return jsonify({'ok': False, 'msg': 'Only Admin can access teacher list'}), 403
        # Get Teacher role
        teacher_role = db.query(Role).filter_by(role_name='Teacher').first()
        if not teacher_role:
            return jsonify({'ok': False, 'msg': 'Teacher role not found'}), 500
        # Get all teachers
        teachers = db.query(Profile).filter_by(role_id=teacher_role.role_id).all()
        result = []
        for teacher in teachers:
            user = db.query(User).filter_by(user_id=teacher.user_id).first()
            username = user.username if user else None
            result.append({
                'profile_id': teacher.profile_id,
                'username': username,
                'first_name': teacher.first_name,
                'last_name': teacher.last_name,
                'email_id': teacher.email_id
            })
        return jsonify({'ok': True, 'teachers': result})
    except Exception as e:
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()


# API to add an announcement
@app.route('/admin/add-announcement', methods=['POST'])
def add_announcement():
    title = request.form.get('title')
    description = request.form.get('description')
    files = request.files.getlist('images')  # Can be empty
    if not title or not description:
        return jsonify({'ok': False, 'msg': 'Title and description are required'}), 400
    image_filenames = []
    # Create directory if not exists (already ensured above)
    for file in files:
        if file and file.filename:
            fname = f"{uuid.uuid4().hex}_{file.filename}"
            path = os.path.join(ANNOUNCEMENT_IMAGE_FOLDER, fname)
            file.save(path)
            image_filenames.append(fname)
    images_str = ','.join(image_filenames) if image_filenames else None
    db = SessionLocal()
    try:
        announcement = Announcement(title=title, description=description, images=images_str)
        db.add(announcement)
        db.commit()
        return jsonify({'ok': True, 'msg': 'Announcement added successfully', 'id': announcement.id})
    except Exception as e:
        db.rollback()
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()


# API to delete an announcement and its images
@app.route('/admin/delete-announcement/<int:announcement_id>', methods=['DELETE'])
def delete_announcement(announcement_id):
    db = SessionLocal()
    try:
        announcement = db.query(Announcement).filter_by(id=announcement_id).first()
        if not announcement:
            return jsonify({'ok': False, 'msg': 'Announcement not found'}), 404
        # Delete associated images from filesystem
        if announcement.images:
            for fname in announcement.images.split(','):
                only_fname = os.path.basename(fname.lstrip('/\\'))
                only_fname = os.path.basename(fname.lstrip('/\\'))
                img_path = os.path.join(ANNOUNCEMENT_IMAGE_FOLDER, only_fname)
                if os.path.isfile(img_path):
                    try:
                        os.remove(img_path)
                    except Exception as e:
                        print(f"Error deleting image {img_path}: {e}")
        db.delete(announcement)
        db.commit()
        return jsonify({'ok': True, 'msg': 'Announcement and images deleted'})
    except Exception as e:
        db.rollback()
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()

# API to validate if a directory exists for a student by email
@app.route('/admin/validate-student-directory/<email>', methods=['GET'])
def validate_student_directory(email):
    db = SessionLocal()
    try:
        profile = db.query(Profile).filter_by(email_id=email).first()
        if not profile:
            return jsonify({'ok': False, 'msg': 'No user found for this email'}), 404
        user = db.query(User).filter_by(user_id=profile.user_id).first()
        if not user:
            return jsonify({'ok': False, 'msg': 'No user found for this email'}), 404
        user_dir = os.path.join(UPLOAD_FOLDER, user.username)
        exists = os.path.isdir(user_dir)
        return jsonify({'ok': True, 'username': user.username, 'directory_exists': exists})
    except Exception as e:
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()

# API to add a new student
@app.route('/admin/add-student', methods=['POST'])
def add_student():
    data = request.get_json() or {}
    username = data.get('username')
    password = data.get('password')
    first_name = data.get('first_name')
    last_name = data.get('last_name')
    email_id = data.get('email_id')
    
    acting_username, err = get_auth_user(request)
    if err:
        return jsonify({'ok': False, 'msg': err}), 401
        
    db = SessionLocal()
    try:
        acting_user = db.query(User).filter_by(username=acting_username).first()
        if not acting_user:
            return jsonify({'ok': False, 'msg': 'Invalid user for token'}), 401
        acting_profile = db.query(Profile).filter_by(user_id=acting_user.user_id).first()
        acting_role = db.query(Role).filter_by(role_id=acting_profile.role_id).first() if acting_profile else None
        if not acting_role or acting_role.role_name not in ('Teacher', 'Admin'):
            return jsonify({'ok': False, 'msg': 'Only Teacher or Admin can add students'}), 403
        if not all([username, password, first_name, last_name, email_id]):
            return jsonify({'ok': False, 'msg': 'All fields are required'}), 400
        # Check if username or email already exists
        if db.query(User).filter_by(username=username).first():
            return jsonify({'ok': False, 'msg': 'Username already exists'}), 400
        if db.query(Profile).filter_by(email_id=email_id).first():
            return jsonify({'ok': False, 'msg': 'Email already exists'}), 400
        # Get Student role
        student_role = db.query(Role).filter_by(role_name='Student').first()
        if not student_role:
            return jsonify({'ok': False, 'msg': 'Student role not found'}), 500
        # Create user first (hashed password)
        user = User(username=username, password=hash_password(password))
        db.add(user)
        db.flush()  # get user_id after insert
        # Now create profile for the user
        profile = Profile(
            user_id=user.user_id,
            role_id=student_role.role_id,
            first_name=first_name,
            last_name=last_name,
            email_id=email_id
        )
        db.add(profile)
        db.commit()
        return jsonify({'ok': True, 'msg': 'Student added successfully', 'username': username, 'password': password})
    except Exception as e:
        db.rollback()
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()

# API to register a new student with generated username and password
@app.route('/admin/register-student', methods=['POST'])
def register_student():
    data = request.get_json() or {}
    first_name = data.get('first_name')
    last_name = data.get('last_name')
    email_id = data.get('email_id')
    department = data.get('department')
    class_name = data.get('class_name')

    acting_username, err = get_auth_user(request)
    if err:
        return jsonify({'ok': False, 'msg': err}), 401

    db = SessionLocal()
    try:
        acting_user = db.query(User).filter_by(username=acting_username).first()
        if not acting_user:
            return jsonify({'ok': False, 'msg': 'Invalid user for token'}), 401

        acting_profile = db.query(Profile).filter_by(user_id=acting_user.user_id).first()
        acting_role = db.query(Role).filter_by(role_id=acting_profile.role_id).first() if acting_profile else None
        if not acting_role or acting_role.role_name not in ('Teacher', 'Admin'):
            return jsonify({'ok': False, 'msg': 'Only Teacher or Admin can add students'}), 403

        if not all([first_name, last_name, email_id]):
            return jsonify({'ok': False, 'msg': 'first_name, last_name, and email_id are required'}), 400

        if not re.match(r"[^@]+@[^@]+\.[^@]+", email_id):
            return jsonify({'ok': False, 'msg': 'Invalid email format'}), 400

        # Check if email already exists
        if db.query(Profile).filter_by(email_id=email_id).first():
            return jsonify({'ok': False, 'msg': 'Email already exists'}), 400

        # Generate username
        base_username = f"{first_name.lower()}.{last_name.lower()}"
        username = base_username
        counter = 1
        while db.query(User).filter_by(username=username).first():
            username = f"{base_username}{counter}"
            counter += 1

        # Generate password meeting complexity requirements
        password = (
            random.choice(string.ascii_uppercase) +
            random.choice(string.ascii_lowercase) +
            random.choice(string.digits) +
            ''.join(random.choices(string.ascii_letters + string.digits, k=5))
        )
        password_list = list(password)
        random.shuffle(password_list)
        password = ''.join(password_list)

        # Get Student role
        student_role = db.query(Role).filter_by(role_name='Student').first()
        if not student_role:
            return jsonify({'ok': False, 'msg': 'Student role not found'}), 500

        # Create user first (hashed password)
        user = User(username=username, password=hash_password(password))
        db.add(user)
        db.flush()  # get user_id after insert

        # Now create profile for the user
        profile = Profile(
            user_id=user.user_id,
            role_id=student_role.role_id,
            first_name=first_name,
            last_name=last_name,
            email_id=email_id,
            department=department,
            class_name=class_name
        )
        db.add(profile)
        db.commit()

        return jsonify({'ok': True, 'msg': 'Student registered successfully', 'username': username, 'password': password})
    except Exception as e:
        db.rollback()
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()


UPLOAD_FOLDER = os.path.join(BASE_DIR, 'uploads')
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
FACE_TOLERANCE = float(os.environ.get('FACE_TOLERANCE', '0.45'))  # lower is stricter; typical 0.4-0.6

# In-memory encoding cache: list of {username, profile_id, encoding(np.array)}
ENCODINGS_CACHE = []

def get_label_mapping():
    # labels: username -> profile_id
    db = SessionLocal()
    try:
        student_role = db.query(Role).filter_by(role_name='Student').first()
        if not student_role:
            return {}
        
        profiles = db.query(Profile).filter_by(role_id=student_role.role_id).all()
        mapping = {}
        for p in profiles:
            user = db.query(User).filter_by(user_id=p.user_id).first()
            if user:
                mapping[user.username] = p.profile_id
        return mapping
    finally:
        db.close()

def rebuild_face_encodings() -> tuple[bool, str]:
    """Build face encodings using face_recognition for all images in uploads/.
    Stores in ENCODINGS_CACHE. Returns (ok, msg)."""
    global ENCODINGS_CACHE
    if not FACE_RECO_AVAILABLE:
        return False, 'face_recognition not available'
    mapping = get_label_mapping()  # username -> profile_id
    encs = []
    total_imgs = 0
    for username, profile_id in mapping.items():
        user_dir = os.path.join(UPLOAD_FOLDER, username)
        if not os.path.isdir(user_dir):
            continue
        for fname in os.listdir(user_dir):
            path = os.path.join(user_dir, fname)
            try:
                image = face_recognition.load_image_file(path)
                # Get first face encoding if present
                enc_list = face_recognition.face_encodings(image)
                if enc_list:
                    encs.append({'username': username, 'profile_id': profile_id, 'encoding': enc_list[0]})
                    total_imgs += 1
            except Exception:
                continue
    ENCODINGS_CACHE = encs
    return (len(ENCODINGS_CACHE) > 0), f'encoded {len(ENCODINGS_CACHE)} faces from {total_imgs} images for {len(mapping)} students'

def predict_from_image_bytes(image_bytes: bytes):
    """Returns (predicted_profile, predicted_username, confidence_or_distance) or (None, None, None) on failure.
    If face_recognition encodings cache is available, uses DL encodings (distance, lower is better).
    Else falls back to LBPH (confidence, lower is better)."""
    if not FACE_RECO_AVAILABLE or not ENCODINGS_CACHE:
        return None, None, None
    try:
        # Use color image for face_recognition
        img_color = Image.open(io.BytesIO(image_bytes)).convert('RGB')
        rgb = np.array(img_color)
        boxes = face_recognition.face_locations(rgb, model='hog')  # fast CPU
        if not boxes:
            return None, None, None
        # Use largest box
        def area(b):
            top, right, bottom, left = b
            return max(0, right-left) * max(0, bottom-top)
        best_box = max(boxes, key=area)
        enc_list = face_recognition.face_encodings(rgb, known_face_locations=[best_box])
        if not enc_list:
            return None, None, None
        query_enc = enc_list[0]
        # Compute distances to cache
        known_encs = [e['encoding'] for e in ENCODINGS_CACHE]
        distances = face_recognition.face_distance(known_encs, query_enc)
        if distances.size == 0:
            return None, None, None
        best_idx = int(np.argmin(distances))
        best_dist = float(distances[best_idx])
        candidate = ENCODINGS_CACHE[best_idx]
        if best_dist <= FACE_TOLERANCE:
            # Matched
            db = SessionLocal()
            try:
                predicted_profile = db.query(Profile).filter_by(profile_id=candidate['profile_id']).first()
                predicted_username = candidate['username']
                return predicted_profile, predicted_username, best_dist
            finally:
                db.close()
        else:
            return None, None, best_dist
    except Exception:
        return None, None, None

@app.route('/auth/login', methods=['POST'])
def login():
    d = request.get_json() or {}
    username = d.get('username')
    password = d.get('password')
    
    if not username or not password:
        return jsonify({'ok': False, 'msg': 'username and password are required'}), 400
        
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(username=username).first()
        if not user:
            return jsonify({'ok': False, 'msg': 'Invalid credentials'}), 401
            
        # Check lock status
        if user.locked_until:
            try:
                locked_time = datetime.datetime.fromisoformat(user.locked_until)
                if datetime.datetime.utcnow() < locked_time:
                    remaining = int((locked_time - datetime.datetime.utcnow()).total_seconds())
                    remaining_mins = max(1, remaining // 60)
                    return jsonify({'ok': False, 'msg': f'Account is locked. Try again in {remaining_mins} minutes.'}), 403
                else:
                    user.is_locked = False
                    user.locked_until = None
                    user.failed_login_attempts = 0
            except Exception:
                pass
                
        # Verify password
        if not check_password(user.password, password):
            user.failed_login_attempts += 1
            if user.failed_login_attempts >= 5:
                user.is_locked = True
                user.locked_until = (datetime.datetime.utcnow() + datetime.timedelta(minutes=15)).isoformat()
                db.commit()
                return jsonify({'ok': False, 'msg': 'Account locked due to 5 failed login attempts. Try again in 15 minutes.'}), 403
            else:
                db.commit()
                return jsonify({'ok': False, 'msg': f'Invalid credentials. {5 - user.failed_login_attempts} attempts remaining.'}), 401
                
        # Password matches! Check if force change is required
        if user.is_first_login or user.force_password_change:
            db.commit()
            return jsonify({
                'ok': True,
                'require_password_change': True,
                'username': user.username
            })
            
        # Reset failed attempts on success
        user.failed_login_attempts = 0
        user.is_locked = False
        user.locked_until = None
        user.last_login_date = datetime.datetime.utcnow().isoformat()
        db.commit()
        
        profile = db.query(Profile).filter_by(user_id=user.user_id).first()
        role = db.query(Role).filter_by(role_id=profile.role_id).first() if profile else None
        role_name = role.role_name if role else None
        
        token = generate_jwt(user.username, role_name)
        return jsonify({
            'ok': True,
            'token': token,
            'username': user.username,
            'role': role_name
        })
    except Exception as e:
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()

# API to get all users (Admin only)
@app.route('/admin/users', methods=['GET'])
def admin_users():
    acting_username, err = get_auth_user(request)
    if err:
        return jsonify({'ok': False, 'msg': err}), 401
        
    db = SessionLocal()
    try:
        # Verify caller is Admin
        acting_user = db.query(User).filter_by(username=acting_username).first()
        if not acting_user:
            return jsonify({'ok': False, 'msg': 'User not found'}), 404
        acting_profile = db.query(Profile).filter_by(user_id=acting_user.user_id).first()
        acting_role = db.query(Role).filter_by(role_id=acting_profile.role_id).first() if acting_profile else None
        if not acting_role or acting_role.role_name != 'Admin':
            return jsonify({'ok': False, 'msg': 'Only Admin can access user list.'}), 403
            
        users_list = []
        all_users = db.query(User).all()
        for u in all_users:
            p = db.query(Profile).filter_by(user_id=u.user_id).first()
            r = db.query(Role).filter_by(role_id=p.role_id).first() if p else None
            role_name = r.role_name if r else 'Unknown'
            users_list.append({
                'user_id': u.user_id,
                'username': u.username,
                'first_name': p.first_name if p else '',
                'last_name': p.last_name if p else '',
                'email_id': p.email_id if p else '',
                'role': role_name,
                'is_first_login': u.is_first_login,
                'is_locked': u.is_locked,
                'locked_until': u.locked_until,
                'force_password_change': u.force_password_change,
                'password_last_changed': u.password_last_changed
            })
        return jsonify({'ok': True, 'users': users_list})
    except Exception as e:
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()

# API to reset user password to a temporary value (Admin only)
@app.route('/admin/users/<username>/reset-password', methods=['POST'])
def admin_reset_password(username):
    acting_username, err = get_auth_user(request)
    if err:
        return jsonify({'ok': False, 'msg': err}), 401
        
    db = SessionLocal()
    try:
        acting_user = db.query(User).filter_by(username=acting_username).first()
        if not acting_user:
            return jsonify({'ok': False, 'msg': 'Admin user not found'}), 404
        acting_profile = db.query(Profile).filter_by(user_id=acting_user.user_id).first()
        acting_role = db.query(Role).filter_by(role_id=acting_profile.role_id).first() if acting_profile else None
        if not acting_role or acting_role.role_name != 'Admin':
            return jsonify({'ok': False, 'msg': 'Only Admin can reset passwords.'}), 403
            
        user = db.query(User).filter_by(username=username).first()
        if not user:
            return jsonify({'ok': False, 'msg': 'Target user not found'}), 404
            
        # Generate temporary password
        temp_pass = ''.join(random.choices(string.ascii_letters + string.digits, k=8))
        user.password = hash_password(temp_pass)
        user.is_first_login = True
        user.force_password_change = True
        user.failed_login_attempts = 0
        user.is_locked = False
        user.locked_until = None
        user.password_last_changed = datetime.datetime.utcnow().isoformat()
        user.reset_by_admin = acting_username
        
        # Log activity
        log_entry = PasswordActivityLog(
            date=datetime.datetime.utcnow().isoformat(),
            admin=acting_username,
            action="Generated Password",
            user=username
        )
        db.add(log_entry)
        db.commit()
        
        return jsonify({
            'ok': True,
            'msg': f"Password for {username} reset successfully.",
            'temporary_password': temp_pass
        })
    except Exception as e:
        db.rollback()
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()

# API to toggle lock status of a user (Admin only)
@app.route('/admin/users/<username>/toggle-lock', methods=['POST'])
def admin_toggle_lock(username):
    acting_username, err = get_auth_user(request)
    if err:
        return jsonify({'ok': False, 'msg': err}), 401
        
    db = SessionLocal()
    try:
        acting_user = db.query(User).filter_by(username=acting_username).first()
        if not acting_user:
            return jsonify({'ok': False, 'msg': 'Admin user not found'}), 404
        acting_profile = db.query(Profile).filter_by(user_id=acting_user.user_id).first()
        acting_role = db.query(Role).filter_by(role_id=acting_profile.role_id).first() if acting_profile else None
        if not acting_role or acting_role.role_name != 'Admin':
            return jsonify({'ok': False, 'msg': 'Only Admin can lock/unlock users.'}), 403
            
        user = db.query(User).filter_by(username=username).first()
        if not user:
            return jsonify({'ok': False, 'msg': 'Target user not found'}), 404
            
        if user.is_locked:
            user.is_locked = False
            user.locked_until = None
            user.failed_login_attempts = 0
            msg = f"User {username} unlocked successfully."
        else:
            user.is_locked = True
            # Lock for 1 year by default on manual toggle lock
            user.locked_until = (datetime.datetime.utcnow() + datetime.timedelta(days=365)).isoformat()
            msg = f"User {username} locked successfully."
            
        db.commit()
        return jsonify({'ok': True, 'msg': msg, 'is_locked': user.is_locked})
    except Exception as e:
        db.rollback()
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()

# API to toggle force password change on next login (Admin only)
@app.route('/admin/users/<username>/force-change', methods=['POST'])
def admin_toggle_force_change(username):
    acting_username, err = get_auth_user(request)
    if err:
        return jsonify({'ok': False, 'msg': err}), 401
        
    db = SessionLocal()
    try:
        acting_user = db.query(User).filter_by(username=acting_username).first()
        if not acting_user:
            return jsonify({'ok': False, 'msg': 'Admin user not found'}), 404
        acting_profile = db.query(Profile).filter_by(user_id=acting_user.user_id).first()
        acting_role = db.query(Role).filter_by(role_id=acting_profile.role_id).first() if acting_profile else None
        if not acting_role or acting_role.role_name != 'Admin':
            return jsonify({'ok': False, 'msg': 'Only Admin can toggle force password change.'}), 403
            
        user = db.query(User).filter_by(username=username).first()
        if not user:
            return jsonify({'ok': False, 'msg': 'Target user not found'}), 404
            
        user.force_password_change = not user.force_password_change
        msg = f"Force password change flag for {username} is now {user.force_password_change}."
        db.commit()
        return jsonify({'ok': True, 'msg': msg, 'force_password_change': user.force_password_change})
    except Exception as e:
        db.rollback()
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()

# API to manually reset password (Admin only)
@app.route('/admin/users/<username>/reset-password-manual', methods=['POST'])
def admin_reset_password_manual(username):
    acting_username, err = get_auth_user(request)
    if err:
        return jsonify({'ok': False, 'msg': err}), 401
        
    data = request.get_json() or {}
    new_password = data.get('new_password')
    if not new_password:
        return jsonify({'ok': False, 'msg': 'new_password is required'}), 400
        
    is_ok, strength_msg = check_password_complexity(new_password)
    if not is_ok:
        return jsonify({'ok': False, 'msg': strength_msg}), 400
        
    db = SessionLocal()
    try:
        acting_user = db.query(User).filter_by(username=acting_username).first()
        if not acting_user:
            return jsonify({'ok': False, 'msg': 'Admin user not found'}), 404
        acting_profile = db.query(Profile).filter_by(user_id=acting_user.user_id).first()
        acting_role = db.query(Role).filter_by(role_id=acting_profile.role_id).first() if acting_profile else None
        if not acting_role or acting_role.role_name != 'Admin':
            return jsonify({'ok': False, 'msg': 'Only Admin can manually reset passwords.'}), 403
            
        user = db.query(User).filter_by(username=username).first()
        if not user:
            return jsonify({'ok': False, 'msg': 'Target user not found'}), 404
            
        user.password = hash_password(new_password)
        user.is_first_login = True
        user.force_password_change = True
        user.failed_login_attempts = 0
        user.is_locked = False
        user.locked_until = None
        user.password_last_changed = datetime.datetime.utcnow().isoformat()
        user.reset_by_admin = acting_username
        
        # Log activity
        log_entry = PasswordActivityLog(
            date=datetime.datetime.utcnow().isoformat(),
            admin=acting_username,
            action="Reset Password",
            user=username
        )
        db.add(log_entry)
        db.commit()
        
        return jsonify({'ok': True, 'msg': f"Password for {username} reset manually by Admin."})
    except Exception as e:
        db.rollback()
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()

# API to generate temporary password (Admin only)
@app.route('/admin/users/<username>/generate-temp-password', methods=['POST'])
def admin_generate_temp_password(username):
    acting_username, err = get_auth_user(request)
    if err:
        return jsonify({'ok': False, 'msg': err}), 401
        
    db = SessionLocal()
    try:
        acting_user = db.query(User).filter_by(username=acting_username).first()
        if not acting_user:
            return jsonify({'ok': False, 'msg': 'Admin user not found'}), 404
        acting_profile = db.query(Profile).filter_by(user_id=acting_user.user_id).first()
        acting_role = db.query(Role).filter_by(role_id=acting_profile.role_id).first() if acting_profile else None
        if not acting_role or acting_role.role_name != 'Admin':
            return jsonify({'ok': False, 'msg': 'Only Admin can generate temporary passwords.'}), 403
            
        user = db.query(User).filter_by(username=username).first()
        if not user:
            return jsonify({'ok': False, 'msg': 'Target user not found'}), 404
            
        profile = db.query(Profile).filter_by(user_id=user.user_id).first()
        role = db.query(Role).filter_by(role_id=profile.role_id).first() if profile else None
        role_name = role.role_name if role else 'Student'
        
        # Generate password matching ROLE@2026#XXX format
        role_prefix = 'STU'
        if role_name == 'Teacher':
            role_prefix = 'TCH'
        elif role_name == 'Admin':
            role_prefix = 'ADM'
            
        temp_pass = f"{role_prefix}@2026#{''.join(random.choices(string.digits, k=3))}"
        
        user.password = hash_password(temp_pass)
        user.is_first_login = True
        user.force_password_change = True
        user.failed_login_attempts = 0
        user.is_locked = False
        user.locked_until = None
        user.password_last_changed = datetime.datetime.utcnow().isoformat()
        user.reset_by_admin = acting_username
        
        # Log activity
        log_entry = PasswordActivityLog(
            date=datetime.datetime.utcnow().isoformat(),
            admin=acting_username,
            action="Generated Password",
            user=username
        )
        db.add(log_entry)
        db.commit()
        
        full_name = f"{profile.first_name} {profile.last_name}" if profile else username
        
        return jsonify({
            'ok': True,
            'msg': f"Temporary password generated successfully.",
            'temporary_password': temp_pass,
            'username': username,
            'name': full_name
        })
    except Exception as e:
        db.rollback()
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()

# API to retrieve password activity logs (Admin only)
@app.route('/admin/users/password-activity-logs', methods=['GET'])
def admin_password_activity_logs():
    acting_username, err = get_auth_user(request)
    if err:
        return jsonify({'ok': False, 'msg': err}), 401
        
    db = SessionLocal()
    try:
        acting_user = db.query(User).filter_by(username=acting_username).first()
        if not acting_user:
            return jsonify({'ok': False, 'msg': 'Admin user not found'}), 404
        acting_profile = db.query(Profile).filter_by(user_id=acting_user.user_id).first()
        acting_role = db.query(Role).filter_by(role_id=acting_profile.role_id).first() if acting_profile else None
        if not acting_role or acting_role.role_name != 'Admin':
            return jsonify({'ok': False, 'msg': 'Only Admin can access password activity logs.'}), 403
            
        logs = db.query(PasswordActivityLog).order_by(PasswordActivityLog.id.desc()).all()
        logs_list = [{
            'id': log.id,
            'date': log.date,
            'admin': log.admin,
            'action': log.action,
            'user': log.user
        } for log in logs]
        
        return jsonify({'ok': True, 'logs': logs_list})
    except Exception as e:
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()

# GET: face dataset stats per username; POST: retrain model from disk
@app.route('/admin/face-dataset', methods=['GET','POST'])
def face_dataset():
    acting_username, err = get_auth_user(request)
    if err:
        return jsonify({'ok': False, 'msg': err}), 401
    db = SessionLocal()
    try:
        acting_user = db.query(User).filter_by(username=acting_username).first()
        if not acting_user:
            return jsonify({'ok': False, 'msg': 'Invalid user for token'}), 401
        acting_profile = db.query(Profile).filter_by(user_id=acting_user.user_id).first()
        acting_role = db.query(Role).filter_by(role_id=acting_profile.role_id).first() if acting_profile else None
        if not acting_role or acting_role.role_name not in ('Teacher', 'Admin'):
            return jsonify({'ok': False, 'msg': 'Only Teacher or Admin allowed'}), 403
        if request.method == 'GET':
            stats = []
            if not os.path.isdir(UPLOAD_FOLDER):
                return jsonify({'ok': True, 'stats': stats})
            for username in os.listdir(UPLOAD_FOLDER):
                path = os.path.join(UPLOAD_FOLDER, username)
                if not os.path.isdir(path):
                    continue
                cnt = len([f for f in os.listdir(path) if os.path.isfile(os.path.join(path, f))])
                stats.append({'username': username, 'count': cnt})
            return jsonify({'ok': True, 'stats': stats})
        else:
            ok_enc, msg_enc = rebuild_face_encodings()
            return jsonify({'ok': ok_enc, 'msg': msg_enc})
    except Exception as e:
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()

@app.route('/admin/add-student-webcam', methods=['POST'])
def add_student_webcam():
    # expects form-data: username, label, image file (image)
    username = request.form.get('username')
    label = request.form.get('label','capture')
    file = request.files.get('image')
    if not username or not file:
        return jsonify({'ok':False,'msg':'username and image required'}),400
    user_dir = os.path.join(UPLOAD_FOLDER, username)
    os.makedirs(user_dir, exist_ok=True)
    fname = f"{label}_{uuid.uuid4().hex[:8]}.jpg"
    path = os.path.join(user_dir, fname)
    file.save(path)
    # after saving, retrain model
    _, enc_msg = rebuild_face_encodings()
    return jsonify({'ok':True,'msg':f'saved {fname}; enc: {enc_msg}'})

@app.route('/attendance/mark', methods=['POST'])
def mark_attendance():
    # Accepts 'frame' file (image) and 'username' (both required)
    db = SessionLocal()
    try:
        username = request.form.get('username')
        frame = request.files.get('frame')
        if not username or not frame:
            db.close()
            return jsonify({'ok': False, 'msg': 'Both username and frame are required'}), 400
        # Find user and profile for the selected username
        user = db.query(User).filter_by(username=username).first()
        if not user:
            db.close()
            return jsonify({'ok': False, 'msg': 'User not found'}), 404
        profile = db.query(Profile).filter_by(user_id=user.user_id).first()
        if not profile:
            db.close()
            return jsonify({'ok': False, 'msg': 'Profile not found'}), 404
        today = datetime.date.today()
        # Check if student has added FaceID (directory exists under uploads/username)
        user_dir = os.path.join(UPLOAD_FOLDER, username)
        if not os.path.isdir(user_dir) or len(os.listdir(user_dir)) == 0:
            db.close()
            return jsonify({'ok': False, 'msg': 'Face ID not added for this student. Please add Face ID first.'}), 400
        
        img_bytes = frame.read()
        predicted_profile, predicted_username, dist = predict_from_image_bytes(img_bytes)
        if predicted_profile is None or predicted_username is None:
            db.close()
            return jsonify({'ok': False, 'msg': 'Face not detected or model not ready'}), 400
        
        # Get the profile and user for the predicted profile_id
        # predicted_username already resolved

        # First ensure the detected face matches the selected username
        if predicted_username != username:
            db.close()
            return jsonify({'ok': False, 'msg': f'Face does not match selected student. Detected: {predicted_username}', 'conf': float(dist)}), 400

        # If it matches, then check if attendance is already marked for today
        already_marked_detected = db.query(Attendance).filter(
            Attendance.student_id == predicted_profile.profile_id,
            Attendance.attendance_date == today
        ).first()
        if already_marked_detected:
            db.close()
            return jsonify({'ok': False, 'msg': f"Attendance already marked for {predicted_username} today", 'conf': float(dist), 'detected_username': predicted_username}), 400

        att = Attendance(
            student_id=profile.profile_id,
            attendance_date=today,
            status='Present'
        )
        db.add(att)
        db.commit()
        db.close()
        return jsonify({'ok': True, 'msg': f'Attendance marked for {username}', 'conf': float(dist)})
    except Exception as e:
        db.rollback()
        db.close()
        return jsonify({'ok': False, 'msg': str(e)}), 500

# API to get attendance records for a student by username and date interval (all roles)
@app.route('/attendance/get-records', methods=['POST'])
def get_attendance_records():
    data = request.get_json() or {}
    username = data.get('username')
    start_date = data.get('start_date')  # 'YYYY-MM-DD'
    end_date = data.get('end_date')      # 'YYYY-MM-DD'
    if not username or not start_date or not end_date:
        return jsonify({'ok': False, 'msg': 'username, start_date, and end_date are required'}), 400
    try:
        start_dt = datetime.datetime.strptime(start_date, '%Y-%m-%d').date()
        end_dt = datetime.datetime.strptime(end_date, '%Y-%m-%d').date()
    except Exception:
        return jsonify({'ok': False, 'msg': 'Invalid date format. Use YYYY-MM-DD'}), 400
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(username=username).first()
        if not user:
            return jsonify({'ok': False, 'msg': 'User not found'}), 404
        profile = db.query(Profile).filter_by(user_id=user.user_id).first()
        if not profile:
            return jsonify({'ok': False, 'msg': 'Profile not found'}), 404
        records = db.query(Attendance).filter(
            Attendance.student_id == profile.profile_id,
            Attendance.attendance_date >= start_dt,
            Attendance.attendance_date <= end_dt
        ).order_by(Attendance.attendance_date.asc()).all()
        result = []
        for r in records:
            result.append({
                'attendance_id': r.attendance_id,
                'attendance_date': r.attendance_date.isoformat(),
                'status': r.status,
                'remarks': r.remarks
            })
        return jsonify({'ok': True, 'records': result})
    except Exception as e:
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()


@app.route('/attendance/predict', methods=['POST'])
def predict_only():
    """Predict without marking attendance. Returns predicted username and confidence."""
    frame = request.files.get('frame')
    if not frame:
        return jsonify({'ok': False, 'msg': 'frame is required'}), 400
    prof, uname, dist = predict_from_image_bytes(frame.read())
    if prof is None or uname is None:
        return jsonify({'ok': False, 'msg': 'Face not detected or model not ready'}), 400
    return jsonify({'ok': True, 'predicted_username': uname, 'conf': dist})


# Unified Complaints API for Admin/Teacher dashboards
@app.route('/complaints', methods=['GET'])
def list_complaints():
    acting_username, err = get_auth_user(request)
    if err:
        return jsonify({'ok': False, 'msg': err}), 401
    db = SessionLocal()
    try:
        acting_user = db.query(User).filter_by(username=acting_username).first()
        if not acting_user:
            return jsonify({'ok': False, 'msg': 'Invalid user for token'}), 401
        acting_profile = db.query(Profile).filter_by(user_id=acting_user.user_id).first()
        acting_role = db.query(Role).filter_by(role_id=acting_profile.role_id).first() if acting_profile else None
        if not acting_role or acting_role.role_name not in ('Teacher', 'Admin'):
            return jsonify({'ok': False, 'msg': 'Only Teacher or Admin can view complaints'}), 403
        q = db.query(Complaint)
        # Admin sees all complaints, Teacher sees only complaints directed to them
        if acting_role.role_name == 'Teacher':
            q = q.filter(Complaint.recipient_id == acting_user.user_id)
        # Filters
        student = request.args.get('student')  # username
        status = request.args.get('status')    # Open/Closed/Resolved
        if status:
            q = q.filter(Complaint.status == status)
        if student:
            u = db.query(User).filter_by(username=student).first()
            if u:
                prof = db.query(Profile).filter_by(user_id=u.user_id).first()
                if prof:
                    q = q.filter(Complaint.student_id == prof.profile_id)
                else:
                    q = q.filter(Complaint.student_id == -1)
            else:
                q = q.filter(Complaint.student_id == -1)
        complaints = q.order_by(Complaint.created_at.desc()).all()
        result = []
        for c in complaints:
            student_profile = db.query(Profile).filter_by(profile_id=c.student_id).first()
            student_user = db.query(User).filter_by(user_id=student_profile.user_id).first() if student_profile else None
            student_name = None
            if student_profile:
                fn = student_profile.first_name or ''
                ln = student_profile.last_name or ''
                student_name = (fn + ' ' + ln).strip()
            # Get recipient info
            recipient_user = db.query(User).filter_by(user_id=c.recipient_id).first()
            recipient_name = None
            if recipient_user:
                recipient_profile = db.query(Profile).filter_by(user_id=recipient_user.user_id).first()
                if recipient_profile:
                    r_fn = recipient_profile.first_name or ''
                    r_ln = recipient_profile.last_name or ''
                    recipient_name = (r_fn + ' ' + r_ln).strip()

            result.append({
                'complaint_id': c.complaint_id,
                'student_username': student_user.username if student_user else None,
                'student_name': student_name,
                'title': c.title,
                'description': c.description,
                'status': c.status,
                'created_at': c.created_at.isoformat(),
                'recipient_name': recipient_name
            })
        return jsonify({'ok': True, 'complaints': result})
    except Exception as e:
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()


@app.route('/complaints/<int:complaint_id>/resolve', methods=['PUT'])
def resolve_complaint(complaint_id: int):
    acting_username, err = get_auth_user(request)
    if err:
        return jsonify({'ok': False, 'msg': err}), 401
    db = SessionLocal()
    try:
        acting_user = db.query(User).filter_by(username=acting_username).first()
        if not acting_user:
            return jsonify({'ok': False, 'msg': 'Invalid user for token'}), 401
        acting_profile = db.query(Profile).filter_by(user_id=acting_user.user_id).first()
        acting_role = db.query(Role).filter_by(role_id=acting_profile.role_id).first() if acting_profile else None
        if not acting_role or acting_role.role_name not in ('Teacher', 'Admin'):
            return jsonify({'ok': False, 'msg': 'Only Teacher or Admin can resolve complaints'}), 403
        c = db.query(Complaint).filter_by(complaint_id=complaint_id).first()
        if not c:
            return jsonify({'ok': False, 'msg': 'Complaint not found'}), 404
        c.status = 'Resolved'
        db.commit()
        return jsonify({'ok': True, 'msg': 'Complaint marked as Resolved'})
    except Exception as e:
        db.rollback()
        return jsonify({'ok': False, 'msg': str(e)}), 500
    finally:
        db.close()


@app.route('/uploads/<path:filename>')
def uploaded_file(filename):
    return send_from_directory(UPLOAD_FOLDER, filename)

if __name__=='__main__':
    print("Rebuilding face encodings cache...")
    ok, msg = rebuild_face_encodings()
    print(f"Face encoding cache built: {ok}, {msg}")
    print('Starting backend with dlib face recognition.')
    app.run(port=5000, debug=True)