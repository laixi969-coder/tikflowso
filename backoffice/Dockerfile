FROM python:3.13-slim-bookworm@sha256:a5a7017efc5969e00ae2b91c8eb0631049a569652aa4ffc4501769049ae45c72
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY backoffice/ backoffice/
COPY web/styles.css web/tools.css web/locale.js web/locale-extra.js web/model-platforms.js web/monitor-capacity.js web/resource-center.js web/
USER 65532:65532
CMD ["python","-m","backoffice.service","--host","0.0.0.0"]
