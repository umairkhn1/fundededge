"""Reset the local database and load demo data.

    python seed.py

Logins: admin@fundededge.test / admin1234, trader@fundededge.test / trader1234
"""
from app import create_app
from bootstrap import seed_demo

app = create_app()
with app.app_context():
    seed_demo(reset=True)
    print("seeded: admin@fundededge.test / admin1234, trader@fundededge.test / trader1234")
