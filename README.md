```bash
pip install -r requirements.txt
cp .env.example .env
python -m tools.seed_demo_data --days 30   # tạo 30 ngày dữ liệu mock vào thư mục data/
streamlit run dashboard/app.py
```