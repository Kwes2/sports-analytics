import os
import json
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

BASE_DIR = Path("/home/kaiden/sports-analytics/national-parks")
DATA_FILE = BASE_DIR / "data.json"
PARKS_FILE = BASE_DIR / "ParksList.json"

def load_parks_list():
    if PARKS_FILE.exists():
        with open(PARKS_FILE, "r") as f:
            return json.load(f)
    return []

def load_data():
    if not DATA_FILE.exists():
        default_data = {
            "users": {
                "Kaiden": {
                    "password": "123",
                    "visited": []
                }
            }
        }
        save_data(default_data)
        return default_data
    with open(DATA_FILE, "r") as f:
        return json.load(f)

def save_data(data):
    temp_file = DATA_FILE.with_suffix(".tmp")
    with open(temp_file, "w") as f:
        json.dump(data, f, indent=4)
    os.replace(temp_file, DATA_FILE)

class ParksAPIHandler(BaseHTTPRequestHandler):
    def send_json(self, code, payload):
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode('utf-8'))

    def do_GET(self):
        if self.path.startswith('/national-parks/api/data'):
            data = load_data()
            parks = load_parks_list()
            public_users = {}
            for username, info in data.get("users", {}).items():
                public_users[username] = {"visited": info.get("visited", [])}
            
            self.send_json(200, {
                "parks": parks,
                "users": public_users
            })
        else:
            self.send_json(404, {"error": "Not found"})

    def do_POST(self):
        content_len = int(self.headers.get('Content-Length', 0))
        body = json.loads(self.rfile.read(content_len).decode('utf-8'))
        data = load_data()

        if self.path == '/national-parks/api/verify':
            user = body.get("user")
            password = body.get("password")
            if user in data["users"] and data["users"][user]["password"] == password:
                self.send_json(200, {"unlocked": True})
            else:
                self.send_json(401, {"unlocked": False, "error": "Wrong password"})

        elif self.path == '/national-parks/api/toggle':
            user = body.get("user")
            password = body.get("password")
            park_id = body.get("park_id")

            if user not in data["users"] or data["users"][user]["password"] != password:
                self.send_json(401, {"error": "Invalid password"})
                return

            visited = data["users"][user].setdefault("visited", [])
            if park_id in visited:
                visited.remove(park_id)
            else:
                visited.append(park_id)

            save_data(data)
            self.send_json(200, {"status": "ok", "visited": visited})

        elif self.path == '/national-parks/api/add_user':
            user = body.get("user", "").strip()
            password = body.get("password", "").strip()

            if not user or not password:
                self.send_json(400, {"error": "Username and password required"})
                return
            if user in data["users"]:
                self.send_json(400, {"error": "User already exists"})
                return

            data["users"][user] = {"password": password, "visited": []}
            save_data(data)
            self.send_json(200, {"status": "created", "user": user})

        else:
            self.send_json(404, {"error": "Not found"})

    def log_message(self, format, *args):
        return

if __name__ == "__main__":
    load_data()
    server = ThreadingHTTPServer(('127.0.0.1', 8003), ParksAPIHandler)
    print("National Parks API running on port 8003...")
    server.serve_forever()