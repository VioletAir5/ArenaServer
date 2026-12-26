from pathlib import Path
p=Path("services/storage/migrate.py")
s=p.read_text().replace("001 and 002 migrations","001 through 003 migrations")
s=s.replace('(2, "002_asset_transfer"))','(2, "002_asset_transfer"), (3, "003_settlement_outbox"))')
p.write_text(s)
