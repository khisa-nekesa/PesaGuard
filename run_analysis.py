from app import app
from analysis import run_analysis

with app.app_context():
    result = run_analysis()
    print(
        f"Scored {result['scored']} transactions, flagged {result['flagged']}, "
        f"skipped {result['not_enough_history']} (not enough history), "
        f"threshold {result['threshold']:.2f}"
    )