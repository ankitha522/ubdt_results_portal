"""Authorized administrator CLI to create staff accounts in MySQL."""
import argparse
import getpass
from werkzeug.security import generate_password_hash

from db import execute_write, log_audit, query_one


def main():
    parser = argparse.ArgumentParser(description="Create an authorized staff account.")
    parser.add_argument("--staff-id", required=True, help="Unique Staff Login ID / Username")
    parser.add_argument("--name", required=True, help="Full name of the staff member")
    parser.add_argument("--department", default="Electronics & Communication", help="Department name")
    parser.add_argument("--email", default="", help="Staff email (optional)")
    parser.add_argument("--role", choices=["staff", "admin"], default="staff", help="Account role")
    parser.add_argument("--password", default=None, help="Password (prompted securely if omitted)")
    args = parser.parse_args()

    staff_id = args.staff_id.strip().upper()
    existing = query_one("SELECT id FROM staff WHERE staff_id = %s", (staff_id,))
    if existing:
        print(f"Error: Staff ID '{staff_id}' already exists.")
        raise SystemExit(1)

    password = args.password
    if not password:
        password = getpass.getpass("Enter password: ")
        confirm = getpass.getpass("Confirm password: ")
        if password != confirm:
            print("Error: Passwords do not match.")
            raise SystemExit(1)

    if len(password) < 6:
        print("Error: Password must be at least 6 characters.")
        raise SystemExit(1)

    execute_write(
        """
        INSERT INTO staff (staff_id, name, department, email, password_hash, role, is_active, created_by)
        VALUES (%s, %s, %s, %s, %s, %s, 1, 'ADMIN_CLI')
        """,
        (
            staff_id,
            args.name.strip(),
            args.department.strip(),
            args.email.strip() or None,
            generate_password_hash(password),
            args.role,
        ),
    )
    log_audit("admin", "ADMIN_CLI", "CREATE_STAFF", "staff", staff_id, f"Created {args.role} account")
    print(f"Success: Created {args.role} account '{staff_id}' for {args.name.strip()}.")


if __name__ == "__main__":
    main()
