import pytest
from sqlalchemy import inspect, select

from app.modules.texts.models import TEXT_MODELS, select_text


@pytest.mark.parametrize("item_type", TEXT_MODELS)
def test_a_query_of_a_text_does_not_read_its_vector(item_type):
    """The quote check reads many rows. Each vector has 4 kB and needs time to parse."""
    model = TEXT_MODELS[item_type]
    assert "embedding" not in str(select_text(model))
    assert "embedding" in str(select(model.embedding))
    assert "embedding" in inspect(model).columns
