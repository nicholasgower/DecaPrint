import pytest
from pydantic import ValidationError

from octoprint.schema.config.feature import FeatureConfig


class TestPrintCancelConfirmationConfig:
    def test_defaults_keep_always_confirming(self):
        config = FeatureConfig()

        assert config.printCancelConfirmation is True
        assert config.printCancelConfirmationAfterMinutes == 0.0
        assert config.printCancelConfirmationAfterLayers == 0

    def test_accepts_positive_thresholds(self):
        config = FeatureConfig(
            printCancelConfirmationAfterMinutes=5.5,
            printCancelConfirmationAfterLayers=3,
        )

        assert config.printCancelConfirmationAfterMinutes == 5.5
        assert config.printCancelConfirmationAfterLayers == 3

    def test_accepts_numeric_strings(self):
        config = FeatureConfig(
            printCancelConfirmationAfterMinutes="5",
            printCancelConfirmationAfterLayers="3",
        )

        assert config.printCancelConfirmationAfterMinutes == 5.0
        assert config.printCancelConfirmationAfterLayers == 3

    @pytest.mark.parametrize("value", [-1, -0.5, -100])
    def test_rejects_negative_minutes(self, value):
        with pytest.raises(ValidationError):
            FeatureConfig(printCancelConfirmationAfterMinutes=value)

    @pytest.mark.parametrize("value", [-1, -100])
    def test_rejects_negative_layers(self, value):
        with pytest.raises(ValidationError):
            FeatureConfig(printCancelConfirmationAfterLayers=value)
