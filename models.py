# models.py
from sqlalchemy import Column, Integer, String, Enum, ForeignKey, Date, Text, Boolean
from sqlalchemy.orm import relationship
from sqlalchemy.ext.declarative import declarative_base

Base = declarative_base()

class User(Base):
    __tablename__ = 'users'
    user_id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(50), unique=True, nullable=False)
    password = Column(String(255), nullable=False)
    
    # Password Management & Security Columns
    is_first_login = Column(Boolean, default=True)
    password_last_changed = Column(String(100), nullable=True)
    failed_login_attempts = Column(Integer, default=0)
    locked_until = Column(String(100), nullable=True)
    is_locked = Column(Boolean, default=False)
    force_password_change = Column(Boolean, default=False)
    otp = Column(String(10), nullable=True)
    otp_expiry = Column(String(100), nullable=True)
    last_login_date = Column(String(100), nullable=True)
    reset_by_admin = Column(String(100), nullable=True)

    profile = relationship('Profile', back_populates='user', uselist=False)
    complaints_received = relationship('Complaint', foreign_keys='Complaint.recipient_id', back_populates='recipient')

# Announcement model
class Announcement(Base):
    __tablename__ = 'announcements'
    id = Column(Integer, primary_key=True, autoincrement=True)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=False)
    images = Column(String(1000))  # Comma-separated image filenames or paths

class Role(Base):
    __tablename__ = 'roles'
    role_id = Column(Integer, primary_key=True, autoincrement=True)
    role_name = Column(Enum('Student', 'Teacher', 'Admin'), nullable=False)
    profiles = relationship('Profile', back_populates='role')

class Profile(Base):
    __tablename__ = 'profiles'
    profile_id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey('users.user_id'))
    role_id = Column(Integer, ForeignKey('roles.role_id'))
    first_name = Column(String(50))
    last_name = Column(String(50))
    email_id = Column(String(100), unique=True)
    department = Column(String(100), nullable=True)
    class_name = Column(String(100), nullable=True)
    user = relationship('User', back_populates='profile')
    role = relationship('Role', back_populates='profiles')
    attendance_records = relationship('Attendance', back_populates='student')

class Attendance(Base):
    __tablename__ = 'attendance'
    attendance_id = Column(Integer, primary_key=True, autoincrement=True)
    student_id = Column(Integer, ForeignKey('profiles.profile_id'), nullable=False)
    attendance_date = Column(Date, nullable=False)
    status = Column(Enum('Present', 'Absent', 'Leave'), nullable=False)
    remarks = Column(String(255))
    student = relationship('Profile', back_populates='attendance_records')

# Complaint model
class Complaint(Base):
    __tablename__ = 'complaints'
    complaint_id = Column(Integer, primary_key=True, autoincrement=True)
    student_id = Column(Integer, ForeignKey('profiles.profile_id'), nullable=False)
    recipient_id = Column(Integer, ForeignKey('users.user_id'), nullable=False)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=False)
    status = Column(Enum('Open', 'Closed', 'Resolved'), default='Open', nullable=False)
    created_at = Column(Date, nullable=False)
    student = relationship('Profile')
    recipient = relationship('User', back_populates='complaints_received')

class PasswordActivityLog(Base):
    __tablename__ = 'password_activity_logs'
    id = Column(Integer, primary_key=True, autoincrement=True)
    date = Column(String(100), nullable=False)
    admin = Column(String(100), nullable=False)
    action = Column(String(100), nullable=False)
    user = Column(String(100), nullable=False)