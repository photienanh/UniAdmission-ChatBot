import os
# Change config here
os.environ["IS_DEVELOPMENT"] = "True"
os.environ["JWT_DURATION"] = str(60 * 60)
os.environ["GEMINI_API_KEY"] = "REDACTED"
