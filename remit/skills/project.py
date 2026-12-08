from remit.domain import RISK_CAP
from remit.models import RegionalProject
from remit.skills.base import BaseAgentSkill


class SyndicateRiskAndImpactMatcherSkill(BaseAgentSkill):
    def catalog(self, governorate):
        return list(RegionalProject.objects.filter(governorate=governorate, verified=True).order_by("code")
                    .values("code", "name", "governorate", "sector", "impact_score", "risk_score"))

    def run(self, governorate):
        choices = [project for project in self.catalog(governorate) if project["risk_score"] <= RISK_CAP]
        return sorted(choices, key=lambda project: (
            -(project["impact_score"] * 7 - project["risk_score"] * 3), project["code"],
        ))
