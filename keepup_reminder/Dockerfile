FROM python:3.11-slim

LABEL io.hass.version="0.1.0" \
      io.hass.type="addon" \
      io.hass.arch="amd64|aarch64|armv7|armhf|i386" \
      org.opencontainers.image.licenses="GPL-3.0-or-later" \
      org.opencontainers.image.source="https://github.com/vasatismart/Home-Assistant-Apps"

# Set environment variables
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Create app and data directories
WORKDIR /
RUN mkdir -p /data

# Copy app code, startup script, and requirements
COPY app/ /app/
COPY requirements.txt /app/
COPY run.sh /
COPY LICENSE COPYRIGHT THIRD_PARTY_NOTICES.md /usr/share/licenses/keepup-reminder/
COPY third_party_licenses/ /usr/share/licenses/keepup-reminder/dependencies/

# Install dependencies
RUN pip install --no-cache-dir -r /app/requirements.txt \
    && chmod +x /run.sh

# Expose port for FastAPI
EXPOSE 11446

# Set /data as a volume for persistent storage
VOLUME ["/data"]

# Start FastAPI app with uvicorn
CMD ["/run.sh"]
