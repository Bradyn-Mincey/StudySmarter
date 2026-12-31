import sys
import urllib.request


def smoke_test(base_url):
    health_url = base_url.rstrip("/") + "/_stcore/health"
    with urllib.request.urlopen(health_url, timeout=10) as response:
        if response.status != 200:
            raise RuntimeError(f"Health check failed: HTTP {response.status}")
    print(f"Healthy: {base_url}")


if __name__ == "__main__":
    smoke_test(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8501")
