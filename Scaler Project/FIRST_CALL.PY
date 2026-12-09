# first_call.py
import os
from dotenv import load_dotenv
from openai import OpenAI
load_dotenv()                  # reads .env
key = os.getenv("GROQ_API_KEY")
if not key:
    raise SystemExit("No GROQ_API_KEY found. Check .env")
# only these two lines name a provider
client = OpenAI(
    api_key=key,
    base_url="https://api.groq.com/openai/v1",
)
response = client.chat.completions.create(
    model="openai/gpt-oss-120b",
    temperature=0.2,           # low: we want consistency
    messages=[
        {"role": "system", "content": "You are a witty travel guide."},
        {"role": "user",   "content": "Suggest one thing to do in Bangalore."},
    ],
)
print(response.choices[0].message.content)
