"""Local entry point for the Momentum Flask application."""

from momentum import create_app


app = create_app()


if __name__ == "__main__":
    app.run(debug=True)
