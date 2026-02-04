import requests
import sys

def test_stats_endpoint():
    # Attempt to test local backend if running
    BASE_URL = "http://localhost:8000"
    try:
        # We use a dummy user_id
        response = requests.get(f"{BASE_URL}/api/stats?user_id=12345")
        if response.status_code == 200:
            data = response.json()
            print("API Response:", data)
            if "bestStreak" in data:
                print("SUCCESS: 'bestStreak' key found in response.")
            else:
                print("FAILURE: 'bestStreak' key NOT found in response.")
                sys.exit(1)
        else:
            print(f"Server returned status code {response.status_code}")
    except requests.exceptions.ConnectionError:
        print("Backend server is not running on localhost:8000. Skipping live test.")

if __name__ == "__main__":
    test_stats_endpoint()
