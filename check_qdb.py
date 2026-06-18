import requests
import json
import urllib.parse

try:
    res = requests.get(f'http://localhost:9000/exec?query={urllib.parse.quote("show tables")}')
    print(res.json())
except Exception as e:
    print("Error:", e)
