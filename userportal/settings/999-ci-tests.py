import os

# Settings for the local fixture test stack that tests/run-tests.sh
# starts (a MariaDB server and a Prometheus that contains the fixture
# data).
# Django applies these settings only when the CI_TESTS environment
# variable is present. The compose app service sets that variable.
# The regular development flow (the tests that read production
# data) therefore stays unchanged.
# See tests/fixtures/README.md for details.
if os.environ.get('CI_TESTS'):
    # The defaults run the tests on the host. They use the published
    # ports of the fixture stack. The compose app service overrides
    # them with the service names of the stack.
    DB_HOST = os.environ.get('CI_TESTS_DB_HOST', '127.0.0.1')
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.mysql',
            'NAME': 'userportal_test',
            'USER': 'userportal_test',
            'PASSWORD': 'userportal_password',
            'HOST': DB_HOST,
            'PORT': '3306',
            'OPTIONS': {
                'charset': 'utf8mb4',
                'use_unicode': True,
            },
        },
        'slurm': {
            'ENGINE': 'django.db.backends.mysql',
            'NAME': 'slurmdbtest',
            'USER': 'userportal_test',
            'PASSWORD': 'userportal_password',
            'HOST': DB_HOST,
            'PORT': '3306',
            'OPTIONS': {},
        },
    }
    # The test stack has no LDAP server.
    # example/local-ci.py replaces the LDAP based helpers
    # (username_to_uid, LdapAllocation, ...).
    # tests/run-tests.sh copies that file to userportal/local.py.

    PROMETHEUS = {
        'url': os.environ.get('CI_TESTS_PROM_URL', 'http://127.0.0.1:9090'),
        'headers': {},
        'filter': {
            'default': "cluster='testcluster'",
        },
    }

    # Django registers the oauth2 JWT URLs only when the feature is
    # enabled (see 43-oauth2jwt.py).
    # tests/tests.py tests these URLs.
    JWT_OAUTH2_AUTH_ENABLED = True

    # The fixtures use a production job with a relabeled identity
    # (see tests/fixtures/README.md)
    CLUSTER_NAME = 'testcluster'
    STORAGE_NAME = 'testcluster-storage'
    COMPUTE_NAME = 'testcluster'
    LUSTRE_FS_NAMES = ['fs1', 'fs2', 'fs3']
    HOSTNAME_DOMAIN = '.test.example.com'
    CLUSTER_NAME_TITLE = 'Testcluster'
    SLURM_TRES = {
        '1001=': 'NVIDIA H100 80GB HBM3',
    }

    # Exporters of the fixture cluster and cost settings.
    # A local 99-local.py loads before this file. It may disable some
    # exporters and set the cost values to None.
    # The tests expect the full cost JSON and the usersummary quotas
    # section. This file therefore sets these values.
    EXPORTER_INSTALLED = [
        'node_exporter',
        'redfish_exporter',
        'lfs_quota',
        'lustre_exporter',
        'slurm_exporter',
    ]
    HARDWARE_OVERHEAD = 1.10
    AMORTIZATION_YEARS = 5
    CPU_CORE_COST_PER_HOUR = 7500 / 64 / (365 * 24 * AMORTIZATION_YEARS) * HARDWARE_OVERHEAD
    GPU_COST_PER_HOUR = 50000 / 4 / (365 * 24 * AMORTIZATION_YEARS) * HARDWARE_OVERHEAD

    ELECTRICITY_COST_PER_KWH = (4.158 / 100)  # in $/kWh
    COOLING_COST_PER_KWH = ELECTRICITY_COST_PER_KWH * 0.25
    CO2_KG_PER_MWH = 0.5
    ELECTRIC_CAR_RANGE_KM_PER_KWH = 1 / 0.151

    CURRENCY_CONVERSION = 1.25  # USD to CAD conversion
    CLOUD_CPU_CORE_COST_PER_HOUR = 2.448 / 64 * CURRENCY_CONVERSION
    CLOUD_GPU_COST_PER_HOUR = 5.672 / 4 * CURRENCY_CONVERSION

    # Test modules that Django does not install by default.
    # The Django settings loader loads INSTALLED_APPS from 10-base.py
    # earlier in the same namespace.
    for app in ['accountstats', 'usersummary']:  # noqa: F821
        if app not in INSTALLED_APPS:  # noqa: F821
            INSTALLED_APPS.append(app)  # noqa: F821
