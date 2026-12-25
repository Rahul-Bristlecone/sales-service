"""Development server. Containers run the service under gunicorn instead (see Dockerfile)."""

from wsgi import app

if __name__ == "__main__":
    # Port 7201 matches SalesHub:Api:BaseUrl in src/App/appsettings.json (http://127.0.0.1:7201/).
    app.run(host="127.0.0.1", port=7201, debug=True)
