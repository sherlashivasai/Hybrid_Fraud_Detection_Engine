from pathlib import Path

from dotenv import load_dotenv

from src.transaction_ingestion import ingest_transactions
from src.deterministic_rules import evaluate_all_transactions
from src.statistical_scorer import score_all_transactions
from src.router import route_all_transactions
from src.llm_investigator import investigate_all_transactions
from src.analyst_feedback import initialize_feedback_schema
from src.evaluation import run_evaluation


PROJECT_ROOT = Path(__file__).resolve().parent


def main():
    load_dotenv(PROJECT_ROOT / ".env")
    database_path = PROJECT_ROOT / "data.db"
    result = ingest_transactions(
        PROJECT_ROOT / "src" / "data" / "transactions.csv",
        database_path,
    )
    print(result)
    rule_result = evaluate_all_transactions(database_path)
    print(rule_result)
    score_result = score_all_transactions(database_path)
    print(score_result)
    router_result = route_all_transactions(database_path)
    print(router_result)
    investigator_result = investigate_all_transactions(database_path)
    print(investigator_result)
    feedback_result = initialize_feedback_schema(database_path)
    print(feedback_result)
    evaluation_result = run_evaluation(database_path)
    print(evaluation_result)


if __name__ == "__main__":
    main()
