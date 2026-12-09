FROM python:3.12-slim

RUN pip install --no-cache-dir \
        google-api-python-client==2.* \
        google-auth-oauthlib==1.* \
        tzdata

COPY app /app
WORKDIR /app
CMD ["python", "-u", "/app/run.py"]
