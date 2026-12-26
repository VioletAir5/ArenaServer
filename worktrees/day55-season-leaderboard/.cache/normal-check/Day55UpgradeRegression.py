"""Normal upgrade from the preceding reviewed storage schema."""

from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
from types import SimpleNamespace

root = Path.cwd()
sys.path[:0] = [str(root), str(root / "tests/storage")]

from StorageMigrationTest import Acceptance, Cluster, require

pg = root.parents[2] / ".cache/postgresql14/root/usr"
args = SimpleNamespace(repository_root=root, pg_bin=pg / "lib/postgresql/14/bin",
                       pg_share=pg / "share/postgresql/14", pg_lib=pg / "lib/x86_64-linux-gnu")
cluster = Cluster(args)
try:
    cluster.start()
    check = Acceptance(args, cluster)
    cluster.sql("CREATE TABLE public.unrelated_guard (id integer PRIMARY KEY); "
                "INSERT INTO public.unrelated_guard VALUES (1);")
    data = subprocess.check_output(["git", "archive", "c6cdd2e", "services/storage/migrate.py",
                                   "services/storage/migrations"])
    with tempfile.TemporaryDirectory(prefix="arena-season-legacy-") as directory:
        prefix = Path(directory)
        with tarfile.open(fileobj=BytesIO(data), mode="r:") as tar:
            for member in tar:
                if member.isfile():
                    target = prefix / member.name
                    require(target.resolve().is_relative_to(prefix), "unexpected migration source")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(tar.extractfile(member).read())
        legacy = prefix / "services/storage/migrate.py"
        applied = subprocess.run([sys.executable, "-B", legacy, "up"], env=cluster.environment(),
                                 text=True, capture_output=True, check=True, timeout=35)
        require(json.loads(applied.stdout)["version"] == 5, "not the previous production head")
    cluster.sql((root / "services/storage/fixtures/seed.sql").read_text(), single=True)
    before = check.data()
    check.migrate("up", changed=True, version=6)
    after = check.data()
    for name, rows in before.items():
        actual = after[name][:5] if name == "public.arena_schema_migrations" else after[name]
        require(rows == actual, f"upgrade changed prior data in {name}")
    require(all(after["arena." + name] == [] for name in ("season_close", "season_standing", "season_reward")),
            "new season tables had unexpected state")
    check.migrate("up", changed=False, version=6)
    report = dict(passed=True, prior_head=5, new_head=6, preserved_tables=len(before),
                  prior_public_guard_preserved=True, repeated_migration_changed=False)
finally:
    cluster.close()
report["private_postgres_cleaned"] = not cluster.root.exists()
(root / ".cache/normal-check/season-legacy-upgrade.json").write_text(json.dumps(report, indent=2) + "\n")
print(json.dumps(report))
