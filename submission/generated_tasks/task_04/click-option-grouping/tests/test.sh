#!/bin/bash
# TaskForge verifier: feature tests (fail_to_pass) + Click regression suite (pass_to_pass).
# Grading uses pytest JUnit XML (full parametrised node ids); CTRF is kept for Harbor tooling.
# Reward is 1 only if every fail_to_pass and every pass_to_pass test passes.
set -u
mkdir -p /logs/verifier

echo "== feature tests =="
cd /tests
python -m pytest -p no:cacheprovider --continue-on-collection-errors -rA \
    --ctrf /logs/verifier/feature_ctrf.json --junitxml=/logs/verifier/feature_junit.xml \
    test_outputs.py \
    2>&1 | tee /logs/verifier/feature-stdout.txt | tail -n 40

echo "== regression tests (baseline Click suite) =="
cd /app
python -m pytest -p no:cacheprovider --continue-on-collection-errors -q \
    --ctrf /logs/verifier/regression_ctrf.json --junitxml=/logs/verifier/regression_junit.xml \
    tests \
    > /logs/verifier/regression-stdout.txt 2>&1
tail -n 5 /logs/verifier/regression-stdout.txt

python /tests/grade.py \
    --fail-to-pass /tests/fail_to_pass.json \
    --pass-to-pass /tests/pass_to_pass.json \
    --feature-report /logs/verifier/feature_junit.xml \
    --regression-report /logs/verifier/regression_junit.xml \
    --out-dir /logs/verifier
