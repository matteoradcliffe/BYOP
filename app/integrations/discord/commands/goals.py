from app.application.personal_plan import PersonalPlan, PersonalPlanReports, personal_plan_path
from app.core.actors import OwnerAuthorizationPolicy


def register_goals_commands(registrar, owner_user_id: str) -> None:
    plan = PersonalPlan(personal_plan_path())
    reports = PersonalPlanReports(plan, OwnerAuthorizationPolicy(owner_discord_id=owner_user_id))
    for name, description in (
        ("wishlist", "Things you want to buy or try, with sizes and notes"),
        ("timeline", "Your junior-to-senior year plan and study-abroad target"),
    ):
        registrar.register_actor_command(name=name, description=description, handler=getattr(reports, name))
