import pytest


@pytest.mark.parametrize("test", ["[if:meer]", "[unless:STRASSE]"])
def test_conditional_skip_without_calling_model(client, test):
    body = {"text": "Straße", "instruction": test + " summarize"}
    response = client.post("/api/workspace/step", json=body)
    assert response.status_code == 200
    assert response.json()["text"] == body["text"]
    assert response.json()["skipped"]


@pytest.mark.parametrize("instruction", ["[if:] summarize", "[unless:abc]", "[if:only"])
def test_bad_condition(client, instruction):
    assert client.post("/api/workspace/step", json={"text": "x", "instruction": instruction}).status_code == 422
