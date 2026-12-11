FROM python:3.12-slim
WORKDIR /app
COPY . .
RUN pip install --no-cache-dir -e .
ENV PORT=8000
EXPOSE 8000
# Set ANTHROPIC_API_KEY (and STUDIO_PASSWORD if the studio is public) when you run it.
CMD ["sh", "-c", "storymaker serve --host 0.0.0.0 --port ${PORT}"]
