-- UBDT College of Engineering, Davangere (VTU Belagavi)
-- Student Marksheet OCR & Academic Results Portal
-- MySQL 8.0+ Database Schema

CREATE DATABASE IF NOT EXISTS ubdt_results_portal
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE ubdt_results_portal;

CREATE TABLE IF NOT EXISTS students (
    id INT AUTO_INCREMENT PRIMARY KEY,
    usn VARCHAR(20) NOT NULL UNIQUE,
    name VARCHAR(120) NOT NULL,
    semester TINYINT NOT NULL,
    branch VARCHAR(10) NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT chk_student_sem CHECK (semester BETWEEN 1 AND 8),
    INDEX idx_students_sem_branch (semester, branch),
    INDEX idx_students_name (name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS staff (
    id INT AUTO_INCREMENT PRIMARY KEY,
    staff_id VARCHAR(40) NOT NULL UNIQUE,
    name VARCHAR(120) NOT NULL,
    department VARCHAR(80) NOT NULL DEFAULT 'Administration',
    email VARCHAR(120) NULL,
    password_hash VARCHAR(255) NOT NULL,
    role ENUM('staff', 'admin') NOT NULL DEFAULT 'staff',
    is_active TINYINT(1) NOT NULL DEFAULT 1,
    created_by VARCHAR(40) NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX idx_staff_role_active (role, is_active)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS subjects (
    id INT AUTO_INCREMENT PRIMARY KEY,
    subject_code VARCHAR(25) NOT NULL,
    subject_name VARCHAR(180) NOT NULL,
    semester TINYINT NOT NULL,
    branch VARCHAR(10) NOT NULL,
    is_cie_only TINYINT(1) NOT NULL DEFAULT 0,
    max_marks DECIMAL(6,2) NOT NULL DEFAULT 100.00,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT chk_subject_sem CHECK (semester BETWEEN 1 AND 8),
    UNIQUE KEY uq_subject_dept_sem_code (branch, semester, subject_code),
    INDEX idx_subjects_dept_sem (branch, semester)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS marksheets (
    id INT AUTO_INCREMENT PRIMARY KEY,
    student_id INT NOT NULL,
    usn VARCHAR(20) NOT NULL,
    student_name VARCHAR(120) NOT NULL,
    semester TINYINT NOT NULL,
    branch VARCHAR(10) NOT NULL,
    original_filename VARCHAR(255) NOT NULL,
    stored_filename VARCHAR(255) NOT NULL UNIQUE,
    file_type VARCHAR(16) NOT NULL,
    file_size INT NOT NULL DEFAULT 0,
    raw_ocr_text LONGTEXT NULL,
    ocr_extracted_json LONGTEXT NULL,
    status ENUM('Draft', 'Submitted', 'Verified', 'Rejected / Correction Required') NOT NULL DEFAULT 'Draft',
    total_subjects INT NOT NULL DEFAULT 0,
    grand_total_marks DECIMAL(8,2) NOT NULL DEFAULT 0.00,
    grand_max_marks DECIMAL(8,2) NOT NULL DEFAULT 0.00,
    overall_percentage DECIMAL(6,2) NOT NULL DEFAULT 0.00,
    staff_remarks TEXT NULL,
    submitted_at DATETIME NULL,
    reviewed_by INT NULL,
    reviewed_at DATETIME NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT fk_marksheets_student FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
    CONSTRAINT fk_marksheets_reviewer FOREIGN KEY (reviewed_by) REFERENCES staff(id) ON DELETE SET NULL,
    CONSTRAINT chk_marksheet_sem CHECK (semester BETWEEN 1 AND 8),
    INDEX idx_marksheets_student (student_id),
    INDEX idx_marksheets_student_sem (student_id, semester),
    INDEX idx_marksheets_usn (usn),
    INDEX idx_marksheets_status (status),
    INDEX idx_marksheets_sem_branch (semester, branch),
    INDEX idx_marksheets_dept_sem_status (branch, semester, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS subject_marks (
    id INT AUTO_INCREMENT PRIMARY KEY,
    marksheet_id INT NOT NULL,
    student_id INT NOT NULL,
    subject_id INT NULL,
    usn VARCHAR(20) NOT NULL,
    semester TINYINT NOT NULL,
    branch VARCHAR(10) NOT NULL,
    subject_code VARCHAR(25) NOT NULL,
    subject_name VARCHAR(180) NOT NULL,
    internal_marks DECIMAL(6,2) NOT NULL,
    internal_max DECIMAL(6,2) NOT NULL DEFAULT 50.00,
    external_marks DECIMAL(6,2) NOT NULL,
    external_max DECIMAL(6,2) NOT NULL DEFAULT 50.00,
    total_marks DECIMAL(6,2) NOT NULL,
    max_marks DECIMAL(6,2) NOT NULL DEFAULT 100.00,
    percentage DECIMAL(6,2) NOT NULL,
    result_status VARCHAR(16) NOT NULL DEFAULT 'PASS',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT fk_marks_marksheet FOREIGN KEY (marksheet_id) REFERENCES marksheets(id) ON DELETE CASCADE,
    CONSTRAINT fk_marks_student FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
    CONSTRAINT fk_marks_subject FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE SET NULL,
    UNIQUE KEY uq_marksheet_subject (marksheet_id, subject_code),
    INDEX idx_marks_subject_code (subject_code),
    INDEX idx_marks_usn (usn),
    INDEX idx_marks_sem_branch (semester, branch),
    INDEX idx_marks_dept_sem_code (branch, semester, subject_code),
    INDEX idx_marks_student_sem_code (student_id, semester, subject_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS audit_logs (
    id INT AUTO_INCREMENT PRIMARY KEY,
    actor_type ENUM('student', 'staff', 'admin', 'system') NOT NULL,
    actor_id VARCHAR(40) NOT NULL,
    action VARCHAR(80) NOT NULL,
    target_type VARCHAR(40) NULL,
    target_id VARCHAR(40) NULL,
    details TEXT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_audit_actor (actor_type, actor_id),
    INDEX idx_audit_target (target_type, target_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
