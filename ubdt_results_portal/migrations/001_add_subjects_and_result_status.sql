-- Migration 001: Add normalized `subjects` table, link `subject_marks.subject_id`,
-- add `subject_marks.result_status`, and add department+semester composite indexes.
-- Compatible with MySQL 8.0+. Running `python init_db.py` also executes this migration
-- idempotently and backfills `subjects`, `subject_id`, and `result_status` for existing rows.

USE ubdt_results_portal;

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

-- Add subject_id column if not present
SET @col_exists := (
    SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'subject_marks' AND COLUMN_NAME = 'subject_id'
);
SET @sql := IF(@col_exists = 0,
    'ALTER TABLE subject_marks ADD COLUMN subject_id INT NULL AFTER student_id',
    'SELECT 1');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- Add result_status column if not present
SET @col_exists := (
    SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'subject_marks' AND COLUMN_NAME = 'result_status'
);
SET @sql := IF(@col_exists = 0,
    'ALTER TABLE subject_marks ADD COLUMN result_status VARCHAR(16) NOT NULL DEFAULT ''PASS'' AFTER percentage',
    'SELECT 1');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- Add foreign key fk_marks_subject if not present
SET @fk_exists := (
    SELECT COUNT(*) FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS
    WHERE CONSTRAINT_SCHEMA = DATABASE() AND TABLE_NAME = 'subject_marks' AND CONSTRAINT_NAME = 'fk_marks_subject'
);
SET @sql := IF(@fk_exists = 0,
    'ALTER TABLE subject_marks ADD CONSTRAINT fk_marks_subject FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE SET NULL',
    'SELECT 1');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- Add composite indexes if not present
SET @idx_exists := (
    SELECT COUNT(*) FROM INFORMATION_SCHEMA.STATISTICS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'marksheets' AND INDEX_NAME = 'idx_marksheets_dept_sem_status'
);
SET @sql := IF(@idx_exists = 0,
    'CREATE INDEX idx_marksheets_dept_sem_status ON marksheets (branch, semester, status)',
    'SELECT 1');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @idx_exists := (
    SELECT COUNT(*) FROM INFORMATION_SCHEMA.STATISTICS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'marksheets' AND INDEX_NAME = 'idx_marksheets_student_sem'
);
SET @sql := IF(@idx_exists = 0,
    'CREATE INDEX idx_marksheets_student_sem ON marksheets (student_id, semester)',
    'SELECT 1');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @idx_exists := (
    SELECT COUNT(*) FROM INFORMATION_SCHEMA.STATISTICS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'subject_marks' AND INDEX_NAME = 'idx_marks_dept_sem_code'
);
SET @sql := IF(@idx_exists = 0,
    'CREATE INDEX idx_marks_dept_sem_code ON subject_marks (branch, semester, subject_code)',
    'SELECT 1');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @idx_exists := (
    SELECT COUNT(*) FROM INFORMATION_SCHEMA.STATISTICS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'subject_marks' AND INDEX_NAME = 'idx_marks_student_sem_code'
);
SET @sql := IF(@idx_exists = 0,
    'CREATE INDEX idx_marks_student_sem_code ON subject_marks (student_id, semester, subject_code)',
    'SELECT 1');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;
