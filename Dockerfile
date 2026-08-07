FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# uid/gid 10001 is the contract with the host state dir
# (/opt/cloudnet/state/sms is installed with -o 10001 -g 10001).
RUN groupadd -g 10001 sms && \
    useradd -u 10001 -g 10001 -M -s /usr/sbin/nologin sms

WORKDIR /srv

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ app/
COPY templates/ templates/
COPY static/ static/

# Pre-compile: the runtime rootfs is read_only, so bytecode must exist now.
RUN python -m compileall -q app

USER sms

CMD ["python", "-m", "app.main"]
