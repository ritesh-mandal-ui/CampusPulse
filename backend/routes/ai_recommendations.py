import re

from flask import Blueprint

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from extensions import db
from models.student import Student
from models.student_skill import StudentSkill
from models.skill import Skill
from models.department import Department
from models.job import Job
from utils.decorators import token_required


ai_bp = Blueprint(
    "ai_recommendations",
    __name__,
    url_prefix="/api/ai"
)


PROFICIENCY_WEIGHT = {
    "BEGINNER": 0.4,
    "INTERMEDIATE": 0.7,
    "ADVANCED": 1.0,
    "EXPERT": 1.0
}


def normalize_text(text):
    if not text:
        return ""

    text = str(text).lower()
    text = re.sub(r"[^a-z0-9+#.\s]", " ", text)
    text = re.sub(r"\s+", " ", text)

    return text.strip()


def calculate_skill_score(student_skills, job_text):
    if not student_skills:
        return 0.0, [], []

    normalized_job_text = normalize_text(job_text)

    matched_skills = []
    missing_skills = []
    total_weight = 0.0
    matched_weight = 0.0

    for skill in student_skills:
        skill_name = normalize_text(skill["skill_name"])

        if not skill_name:
            continue

        proficiency = normalize_text(
            skill.get("proficiency") or ""
        ).upper()

        weight = PROFICIENCY_WEIGHT.get(
            proficiency,
            0.7
        )

        total_weight += weight

        if skill_name in normalized_job_text:
            matched_weight += weight
            matched_skills.append({
                "skill_name": skill["skill_name"],
                "proficiency": skill.get("proficiency")
            })

    if total_weight > 0:
        score = matched_weight / total_weight
    else:
        score = 0.0

    return score, matched_skills, missing_skills


def extract_job_skills(job_text, available_skills):
    normalized_job_text = normalize_text(job_text)

    detected = []

    for skill in available_skills:
        skill_name = normalize_text(skill.skill_name)

        if not skill_name:
            continue

        if skill_name in normalized_job_text:
            detected.append(skill.skill_name)

    return detected


def calculate_cgpa_score(student_cgpa, minimum_cgpa):
    if minimum_cgpa is None:
        return 1.0

    if student_cgpa is None:
        return 0.0

    student_cgpa = float(student_cgpa)
    minimum_cgpa = float(minimum_cgpa)

    if student_cgpa < minimum_cgpa:
        return 0.0

    margin = student_cgpa - minimum_cgpa

    return min(
        1.0,
        0.6 + (margin / 2.0) * 0.4
    )


def calculate_nlp_similarity(student_text, job_text):
    student_text = normalize_text(student_text)
    job_text = normalize_text(job_text)

    if not student_text or not job_text:
        return 0.0

    vectorizer = TfidfVectorizer(
        stop_words="english",
        ngram_range=(1, 2)
    )

    try:
        matrix = vectorizer.fit_transform([
            student_text,
            job_text
        ])
    except ValueError:
        return 0.0

    similarity = cosine_similarity(
        matrix[0:1],
        matrix[1:2]
    )[0][0]

    return float(similarity)


@ai_bp.route("/job-recommendations", methods=["GET"])
@token_required
def job_recommendations(payload):
    if payload["role"] != "STUDENT":
        return {
            "error": "Only students can access AI job recommendations"
        }, 403

    student = Student.query.filter_by(
        user_id=payload["user_id"]
    ).first()

    if not student:
        return {
            "error": "Student profile not found"
        }, 404

    department = Department.query.get(
        student.department_id
    )

    student_skills = StudentSkill.query.filter_by(
        student_id=student.student_id
    ).all()

    skill_ids = [
        student_skill.skill_id
        for student_skill in student_skills
    ]

    skills = Skill.query.filter(
        Skill.skill_id.in_(skill_ids)
    ).all() if skill_ids else []

    skill_data = [
        {
            "skill_id": skill.skill_id,
            "skill_name": skill.skill_name,
            "proficiency": next(
                (
                    student_skill.proficiency
                    for student_skill in student_skills
                    if student_skill.skill_id == skill.skill_id
                ),
                None
            )
        }
        for skill in skills
    ]

    student_skill_names = [
        skill["skill_name"]
        for skill in skill_data
    ]

    student_text = " ".join(
        student_skill_names
        + [
            department.department_name
            if department
            else ""
        ]
    )

    available_skills = Skill.query.all()

    jobs = Job.query.order_by(
        Job.job_id
    ).all()

    recommendations = []

    for job in jobs:
        job_text = " ".join(
            [
                job.job_title or "",
                job.job_description or "",
                job.company.company_name
                if job.company
                else "",
                job.company.industry
                if job.company and job.company.industry
                else ""
            ]
        )

        minimum_cgpa = (
            float(job.minimum_cgpa)
            if job.minimum_cgpa is not None
            else None
        )

        student_cgpa = (
            float(student.cgpa)
            if student.cgpa is not None
            else None
        )

        cgpa_eligible = (
            minimum_cgpa is None
            or (
                student_cgpa is not None
                and student_cgpa >= minimum_cgpa
            )
        )

        status = (
            str(job.job_status).upper()
            if job.job_status
            else ""
        )

        is_open = status == "OPEN"

        eligible = cgpa_eligible and is_open

        nlp_score = calculate_nlp_similarity(
            student_text,
            job_text
        )

        skill_score, matched_skills, _ = calculate_skill_score(
            skill_data,
            job_text
        )

        job_detected_skills = extract_job_skills(
            job_text,
            available_skills
        )

        student_skill_names_normalized = {
            normalize_text(skill)
            for skill in student_skill_names
        }

        potential_skill_gaps = [
            skill
            for skill in job_detected_skills
            if normalize_text(skill)
            not in student_skill_names_normalized
        ]

        cgpa_score = calculate_cgpa_score(
            student_cgpa,
            minimum_cgpa
        )

        overall_score = (
            (skill_score * 0.45)
            + (nlp_score * 0.35)
            + (cgpa_score * 0.20)
        )

        if not eligible:
            overall_score *= 0.35

        reasons = []

        if cgpa_eligible:
            if minimum_cgpa is not None:
                reasons.append(
                    f"CGPA requirement satisfied ({student_cgpa:.2f} >= {minimum_cgpa:.2f})"
                )
            else:
                reasons.append(
                    "No minimum CGPA requirement"
                )
        else:
            reasons.append(
                f"CGPA requirement not satisfied ({student_cgpa if student_cgpa is not None else 'N/A'} < {minimum_cgpa})"
            )

        if matched_skills:
            for matched_skill in matched_skills[:5]:
                proficiency = matched_skill["proficiency"]

                if proficiency:
                    reasons.append(
                        f"{matched_skill['skill_name']} matched ({proficiency})"
                    )
                else:
                    reasons.append(
                        f"{matched_skill['skill_name']} matched"
                    )

        if nlp_score >= 0.35:
            reasons.append(
                "Strong profile-to-job text similarity"
            )
        elif nlp_score >= 0.15:
            reasons.append(
                "Relevant profile-to-job text similarity"
            )

        if not is_open:
            reasons.append(
                f"Job is currently {status.lower()}"
            )

        recommendations.append({
            "job_id": job.job_id,
            "job_title": job.job_title,
            "company_name": (
                job.company.company_name
                if job.company
                else None
            ),
            "industry": (
                job.company.industry
                if job.company
                else None
            ),
            "job_description": job.job_description,
            "minimum_cgpa": minimum_cgpa,
            "student_cgpa": student_cgpa,
            "salary_lpa": (
                float(job.salary_lpa)
                if job.salary_lpa is not None
                else None
            ),
            "application_deadline": (
                job.application_deadline.isoformat()
                if job.application_deadline
                else None
            ),
            "job_status": job.job_status,
            "eligible": eligible,
            "match_score": round(
                overall_score * 100,
                1
            ),
            "skill_match_score": round(
                skill_score * 100,
                1
            ),
            "nlp_similarity_score": round(
                nlp_score * 100,
                1
            ),
            "cgpa_score": round(
                cgpa_score * 100,
                1
            ),
            "matched_skills": matched_skills,
            "potential_skill_gaps": potential_skill_gaps,
            "reasons": reasons
        })

    recommendations.sort(
        key=lambda item: (
            item["eligible"],
            item["match_score"]
        ),
        reverse=True
    )

    return {
        "student": {
            "student_id": student.student_id,
            "full_name": student.full_name,
            "department": (
                department.department_name
                if department
                else None
            ),
            "cgpa": (
                float(student.cgpa)
                if student.cgpa is not None
                else None
            ),
            "skills": skill_data
        },
        "engine": {
            "method": "Hybrid TF-IDF + Skill Matching + CGPA Eligibility",
            "weights": {
                "skill_match": 45,
                "nlp_similarity": 35,
                "cgpa": 20
            }
        },
        "recommendations": recommendations
    }