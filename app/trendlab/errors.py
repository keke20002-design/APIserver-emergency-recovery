class TrendLabCreditError(RuntimeError):
    """Gemini billing failure, distinct from an empty topic result."""


def raise_if_credit_error(error: Exception) -> None:
    message = str(error).lower()
    if str(getattr(error, "code", "")) == "402" or any(
        marker in message
        for marker in ("402 resource_exhausted", "prepayment credits are depleted", "insufficient credits")
    ):
        raise TrendLabCreditError(
            "Gemini API 크레딧 부족으로 분석하지 못했습니다. Google AI Studio에서 크레딧을 충전한 후 다시 시도해주세요."
        ) from error
