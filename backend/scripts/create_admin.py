"""Interactive CLI to securely create or promote an Ocozan administrator.

No passwords are hardcoded or echoed to the terminal.
Usage: python -m backend.scripts.create_admin
"""
import getpass
import sys

from ..auth.security import hash_password, is_valid_email, normalize_email, password_policy_errors
from ..database import repositories as repo
from ..database.connection import connect, transaction
from ..database.schema import init_db


def main() -> int:
    print("\n=== Ocozan Secure Admin Setup ===")
    conn = connect()
    try:
        init_db(conn)
        email = normalize_email(input("Admin email: "))
        if not is_valid_email(email):
            print("Error: Invalid email address.")
            return 1

        existing = repo.get_user_auth_row(conn, email)
        if existing:
            if existing["role"] == "admin":
                print(f"'{email}' is already an admin.")
                return 0
            confirm = input(f"Account '{email}' exists as a regular user. Promote to admin? [y/N]: ").strip().lower()
            if confirm == "y":
                with transaction(conn):
                    repo.set_user_role(conn, existing["id"], "admin")
                    repo.set_user_active(conn, existing["id"], True)
                    repo.write_audit(conn, None, "admin.promoted_via_cli", "user", existing["id"])
                print("Done! User promoted to admin.")
                return 0
            print("Cancelled.")
            return 0

        full_name = input("Admin full name: ").strip()
        if len(full_name) < 2:
            print("Error: Full name must be at least 2 characters.")
            return 1

        password = getpass.getpass("Admin password (hidden): ")
        confirm_pw = getpass.getpass("Confirm password (hidden): ")
        if password != confirm_pw:
            print("Error: Passwords do not match.")
            return 1

        problems = password_policy_errors(password)
        if problems:
            print("Error: Password must contain " + ", ".join(problems) + ".")
            return 1

        pw_hash, pw_salt = hash_password(password)
        with transaction(conn):
            user = repo.create_user(conn, full_name, email, pw_hash, pw_salt, role="admin")
            repo.write_audit(conn, user["id"], "admin.created_via_cli", "user", user["id"])
        print(f"Success! Admin account created for {user['email']} (ID {user['id']}).")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
