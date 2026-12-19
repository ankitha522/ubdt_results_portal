"""Initialize MySQL database schema and default administrator account."""
from config import Config
from db import init_database


if __name__ == "__main__":
    print(f"Initializing database '{Config.MYSQL_DB}' on {Config.MYSQL_HOST}:{Config.MYSQL_PORT}...")
    init_database(seed_admin=True)
    print("Database schema ready.")
    print(f"Default Administrator ID: {Config.DEFAULT_ADMIN_ID}")
    print("Run `python create_staff.py` or log in as Admin to create authorized staff accounts.")
