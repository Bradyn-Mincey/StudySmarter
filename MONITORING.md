# Deployment Monitoring

## Health check

- Streamlit health: `/_stcore/health`
- Docker health check: included in `Dockerfile`
- Smoke check: `python smoke_test.py http://127.0.0.1:8501`

## Recommended production alerts

- Health endpoint not returning HTTP 200
- Process restart count increasing
- Database disk usage above 80 percent
- OpenAI HTTP errors or rate-limit responses
- Backup failures
- Password-reset token or authentication failure spikes

Keep secrets in environment variables or the deployment secret manager. Do not commit `.env` or SQLite data files.
