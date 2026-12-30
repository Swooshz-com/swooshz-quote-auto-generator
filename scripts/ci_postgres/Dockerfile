# The PostgreSQL 17 image CI's test database runs, pinned by its digest. scripts/start_ci_postgres.py reads this
# line and downloads that exact image from the first registry that serves it. Never built. Dependabot's weekly
# Docker check (.github/dependabot.yml) reads it here and opens a pull request when postgres:17 has moved on.
FROM postgres:17@sha256:00bac32e99d4924150fa2a55aa5ae7ef0cea493b04f9484af55219ca20152a57
