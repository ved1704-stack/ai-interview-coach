from dotenv import load_dotenv
load_dotenv()
from groq import Groq

for m in sorted(Groq().models.list().data, key=lambda x: x.id):
    print(m.id)
    