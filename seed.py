"""Reset the local database and load the starting data.

    python seed.py

Logins: admin@fundededge.com / admin1234, trader@fundededge.com / trader1234
"""
from app import create_app
from bootstrap import seed_data

app = create_app()
with app.app_context():
    seed_data(reset=True)
    print("seeded: admin@fundededge.com / admin1234, trader@fundededge.com / trader1234")
