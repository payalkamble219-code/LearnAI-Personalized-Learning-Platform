import sys
sys.path.insert(0, '.')
from database.data import create_tables
create_tables()
print("Tables created successfully")