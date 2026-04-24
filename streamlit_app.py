# This file tells Streamlit Cloud which file to run.
# It re-exports the app from the frontend folder.
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Streamlit Cloud runs this file directly.
# We exec the actual app so all st.* calls happen in the right context.
exec(open(os.path.join(os.path.dirname(__file__), "frontend", "app.py")).read())
