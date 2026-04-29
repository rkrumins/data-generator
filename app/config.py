import os


class Settings:
    """Environment-driven configuration."""

    def __init__(self):
        self.falkordb_host: str = os.getenv("FALKORDB_HOST", "localhost")
        self.falkordb_port: int = int(os.getenv("FALKORDB_PORT", "6379"))
        self.service_port: int = int(os.getenv("SERVICE_PORT", "8090"))


settings = Settings()
