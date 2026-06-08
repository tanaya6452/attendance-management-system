# SmartAttendance-backend

for running front-end
 cd C:\SE_Final\Smart-attendance-frontend
 Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
 npm install
 npm start

for running backend

 cd C:\SE_Final\Smart-attendance-backend
 Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\venv\Scripts\Activate.ps1
$env:FLASK_APP = "app.py"
$env:FACE_TOLERANCE = "0.5"
python -m flask run -p 5000

cd "C:\SE_Final\SE_Facial_attendence"
git remote remove origin
git remote add origin https://github.com/Samiksha267/SE_Facial_attendence.git
git fetch origin
git checkout main
git add -A
git commit -m "Push full local project"
git push origin main --force


