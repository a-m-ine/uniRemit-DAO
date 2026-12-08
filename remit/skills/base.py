from abc import ABC, abstractmethod


class BaseAgentSkill(ABC):
    @abstractmethod
    def run(self, *args, **kwargs):
        """Return a typed result, without bypassing the domain policy."""
