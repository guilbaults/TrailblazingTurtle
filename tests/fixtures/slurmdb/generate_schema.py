#!/usr/bin/env python3
"""Generate tests/fixtures/slurmdb/schema.sql from the slurm Django models.

The table names use the fixture cluster (testcluster). The script
reads the cluster name from the CI_TESTS settings
(userportal/settings/999-ci-tests.py).
Run the script in the app service container. The fixture stack must
be running, because Django connects to the database to build the
DDL.

    docker compose -f tests/fixtures/docker-compose.yml up -d
    docker compose -f tests/fixtures/docker-compose.yml run --rm app \\
        python tests/fixtures/slurmdb/generate_schema.py > tests/fixtures/slurmdb/schema.sql
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', '..'))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'userportal.settings')

if not os.environ.get('CI_TESTS'):
    sys.exit('run with CI_TESTS=1 so the schema matches the fixture cluster')

import django  # noqa: E402

django.setup()

from django.db import connections  # noqa: E402
from slurm.models import AcctTable, AssocTable, EventTable, JobTable  # noqa: E402

# Create AssocTable before JobTable.
# JobTable references AssocTable with a foreign key.
with connections['slurm'].schema_editor(collect_sql=True) as schema:
    for model in [AcctTable, AssocTable, JobTable, EventTable]:
        schema.create_model(model)
for sql in schema.collected_sql:
    # MariaDB rejects BLOB and TEXT primary keys without a key
    # length (error 1170).
    # A utf8mb4 varchar(1024) column exceeds the 3072-byte index
    # limit. The real slurmdb uses CHAR columns. The fixture data
    # fits in varchar(255). The script converts the Django longtext
    # fields to varchar(255).
    print(sql.replace('longtext', 'varchar(255)'))
