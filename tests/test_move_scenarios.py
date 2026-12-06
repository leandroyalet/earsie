"""earsie move takes a requirement's scenarios along when that is safe."""

import json

from tests.conftest import run

FIRST = "The platform shall hash each password."
SECOND = "The platform shall log each sign-in."


def data(result):
    return json.loads(result.stdout)


def setup(repo, feature_text):
    for text in (FIRST, SECOND):
        assert run("new", "-c", "platform", "-f", "login", "--text", text).exit_code == 0
    path = repo / "requirements" / "platform" / "login.feature"
    path.write_text(feature_text)
    assert run("approve", "PLAT-001", "PLAT-002").exit_code == 0
    assert run("approve", str(path)).exit_code == 0
    return path


OWN = (
    "Feature: Login\n\n"
    "  @PLAT-001 @draft\n  Scenario: Hashed\n    Given a password\n    When it is saved\n"
    "    Then only its hash is stored\n\n"
    "  @PLAT-002 @draft\n  Scenario: Logged\n    Given a user\n    When they sign in\n"
    "    Then the sign-in is logged\n\n"
    "  @PLAT-001 @PLAT-002 @draft\n  Scenario: Both\n    Given a user\n    When they sign in\n"
    "    Then the password hash is checked and the sign-in logged\n"
)


def test_moving_a_requirement_takes_its_own_scenarios(repo):
    origin = setup(repo, OWN)
    r = run("move", "PLAT-001", "-c", "platform", "-f", "passwords", "--json")
    out = data(r)
    assert r.exit_code == 0, out
    row = out["requirements"][0]
    assert row["scenarios"] == ["Hashed"]
    assert row["scenarios_kept"] == [
        "'Both' also tests PLAT-002, which stays; it is left in requirements/platform/login.feature"
    ]
    target = repo / "requirements" / "platform" / "passwords.feature"
    moved = target.read_text()
    assert moved.startswith("Feature: Passwords\n\n  @PLAT-001 @approved-")
    assert "Scenario: Hashed\n    Given a password\n" in moved
    left = origin.read_text()
    assert "Hashed" not in left and "Logged" in left and "Both" in left
    assert "\n\n\n" not in left
    report = data(run("check", "--json"))
    assert report["valid"] is True, report
    assert report["summary"]["warnings"] == 0  # the approvals are still recorded and valid


def test_scenarios_stay_when_their_file_has_a_background(repo):
    origin = setup(
        repo,
        OWN.replace(
            "Feature: Login\n\n", "Feature: Login\n\n  Background:\n    Given the sign-in page\n\n"
        ),
    )
    out = data(run("move", "PLAT-002", "-c", "platform", "-f", "audit", "--json"))
    row = out["requirements"][0]
    assert row["scenarios"] == []
    assert any("Background" in k and "'Logged'" in k for k in row["scenarios_kept"])
    assert "Logged" in origin.read_text()
    assert not (repo / "requirements" / "platform" / "audit.feature").exists()


def test_a_scenario_whose_name_is_taken_in_the_target_stays(repo):
    origin = setup(repo, OWN)
    target = repo / "requirements" / "platform" / "audit.feature"
    target.write_text("Feature: Audit\n\n  @draft\n  Scenario: Logged\n    Given x\n    Then y\n")
    out = data(run("move", "PLAT-002", "-c", "platform", "-f", "audit", "--json"))
    assert out["requirements"][0]["scenarios"] == []
    assert any("already has a scenario named 'Logged'" in k
               for k in out["requirements"][0]["scenarios_kept"])  # fmt: skip
    assert "Logged" in origin.read_text()


def test_moving_two_requirements_together_takes_their_shared_scenario(repo):
    origin = setup(repo, OWN)
    out = data(run("move", "PLAT-001", "PLAT-002", "-c", "platform", "-f", "accounts", "--json"))
    assert out["requirements"][0]["scenarios"] == ["Hashed", "Logged", "Both"]
    assert out["requirements"][0]["scenarios_kept"] == []
    assert "Scenario" not in origin.read_text()
    assert data(run("check", "--json"))["valid"] is True
