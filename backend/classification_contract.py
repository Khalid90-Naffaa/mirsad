"""Shared strict image classification contract for cloud providers."""
import re
from pathlib import Path
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

PROMPT_PATH = Path(__file__).parent / 'prompts' / 'visual_pollution_ar.txt'
CATEGORIES = ('litter', 'construction_debris', 'damaged_sidewalk', 'graffiti')
SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'properties': {
        'label': {'type': 'string', 'enum': ['clean', 'visual_pollution', 'uncertain']},
        'categories': {'type': 'array', 'items': {'type': 'string', 'enum': list(CATEGORIES)}},
        'reason': {'type': 'string'},
    }, 'required': ['label', 'categories', 'reason'],
}


class ImageClassification(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    label: Literal['clean', 'visual_pollution', 'uncertain']
    categories: list[Literal['litter', 'construction_debris', 'damaged_sidewalk', 'graffiti']] = Field(max_length=4)
    reason: str = Field(min_length=5, max_length=600)

    @model_validator(mode='after')
    def coherent(self):
        if len(self.categories) != len(set(self.categories)):
            raise ValueError('Duplicate categories')
        if (self.label == 'visual_pollution') != bool(self.categories):
            raise ValueError('Categories must match label')
        if not re.search(r'[\u0621-\u064a]', self.reason):
            raise ValueError('Arabic reason required')
        return self

