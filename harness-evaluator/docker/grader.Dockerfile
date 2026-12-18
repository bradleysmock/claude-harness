# Grader image: a fixed interpreter and test runner, independent of anything
# the agent wrote. Graders run with --network none.
FROM python:3.12-slim
RUN pip install --no-cache-dir "pytest==8.3.4"
