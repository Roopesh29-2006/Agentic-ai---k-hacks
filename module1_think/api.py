"""Module 1: Think. The functions other modules call through shared.connect."""
from .agents import propose
from .changes import read_change
from .judges import judge
from .questions import next_question
from .reader import read_report

__all__ = ["next_question", "read_report", "read_change", "propose", "judge"]
