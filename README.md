# Mobile + Laptop AI Job Hunter & Auto-Apply Agent (Zero C++ Compiler Edition)

## 1. Setup on Windows Laptop
1. Place `Madhan_Mohan_Konam_SDE2_Resume-v2.docx` inside this folder.
2. Create and activate a virtual environment:
   ```cmd
   python -m venv venv
   venv\Scripts\activate
   pip install -r requirements.txt
   playwright install chromium
   ```
3. Set your API key:
   ```cmd
   set OPENAI_API_KEY=your_api_key_here
   ```
4. Start the server:
   ```cmd
   uvicorn app:app --host 0.0.0.0 --port 8000
   ```
