# 🎓 Smart Attendance Management System

A modern AI-powered Attendance Management System designed for schools and colleges. The system combines facial recognition, role-based access control, attendance tracking, announcements, complaints management, and administrative controls into a single platform.

## 🚀 Features

### 👨‍💼 Admin Panel

* Manage students and teachers
* View attendance records
* Reset student and teacher passwords
* Create and manage announcements
* Monitor complaints and feedback
* Manage user accounts

### 👩‍🏫 Teacher Panel

* Mark attendance automatically using facial recognition
* Manual attendance management
* View attendance records
* Publish announcements
* Manage student attendance data

### 👨‍🎓 Student Panel

* View attendance percentage
* Access announcements
* Submit complaints and feedback
* Update account settings
* Reset password

### 🤖 Face Recognition Module

* OpenCV-based face detection
* Automated attendance marking
* Student face registration
* Real-time camera scanning

---

## 🛠️ Tech Stack

### Frontend

* React.js
* HTML5
* CSS3
* JavaScript

### Backend

* Python Flask
* REST APIs

### Face Recognition

* OpenCV
* LBPH Face Recognition

### Database

* SQLite

---

## 📁 Project Structure

```text
SE_Final/
├── Smart-attendance-frontend/
├── Smart-attendance-backend/
└── SE_Facial_attendence/
```

---

## ⚙️ Frontend Setup

```bash
cd Smart-attendance-frontend
npm install
npm start
```

Frontend runs on:

```text
http://localhost:3000
```

---

## ⚙️ Backend Setup

```bash
cd Smart-attendance-backend

.\venv\Scripts\Activate.ps1

$env:FLASK_APP="app.py"
$env:FACE_TOLERANCE="0.5"

python -m flask run -p 5000
```

Backend runs on:

```text
http://localhost:5000
```

---

## 🔐 Authentication Features

* Login System
* Role-Based Access Control
* Password Reset
* Admin Password Management
* Student Password Management
* Teacher Password Management

---

## 🎨 UI Features

* Modern pastel-themed interface
* Responsive dashboard design
* Student-friendly layouts
* Teacher productivity workspace
* Administrative control center

---

## 📸 Screenshots

Add screenshots of:

* Login Page
* Admin Dashboard
* Teacher Dashboard
* Student Dashboard
* Face Recognition Attendance Scanner

---

## 🔮 Future Enhancements

* Email Notifications
* Mobile Application
* Attendance Analytics Dashboard
* Cloud Database Integration
* QR Attendance Support
* AI Attendance Reports

---

## 👩‍💻 Developer

**Tanaya Jade**

B.Tech Computer Engineering Student

---

## 📄 License

This project is developed for educational and academic purposes.
