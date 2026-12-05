"""Small example of AnshPy's explicit lazy aliases."""

import anshpy as ap

values = ap.data.np.array([1, 2, 3])
frame = ap.data.pd.DataFrame({"value": values})
response = ap.web.requests.get("https://example.com", timeout=10)
roll = ap.stdlib.random.randint(1, 6)

print(frame)
print(response.status_code)
print(roll)
