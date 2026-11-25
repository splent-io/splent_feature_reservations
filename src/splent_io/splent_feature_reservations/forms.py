"""The booking form. The fields carry no validators: the service checks the
booking and says what is wrong in words people understand; the form only
guards against cross-site posts."""

from flask_babel import lazy_gettext as _l
from flask_wtf import FlaskForm
from wtforms import RadioField, SelectField, StringField, TextAreaField

from splent_io.splent_feature_reservations.models import MODE_MODEL, MODES


#: The last option of the model list: «Otro de Hugging Face…».
OTHER = "__other__"
#: The last size of a notebook: the GB typed by hand.
CODE_OTHER = "other"


class ReservationForm(FlaskForm):
    mode = RadioField(
        _l("What will you do?"), choices=list(MODES.items()), default=MODE_MODEL
    )
    model_pick = SelectField(_l("Model"), choices=[], validate_choice=False)
    model = StringField(
        _l("Hugging Face model"),
        render_kw={
            "placeholder": _l("organization/model or Hugging Face link"),
            "autocomplete": "off",
            "spellcheck": "false",
        },
    )
    memory_gb = StringField(
        _l("RAM (GB)"), render_kw={"type": "number", "min": 1, "step": 1}
    )
    code_gb = RadioField(_l("Memory"), choices=[], validate_choice=False)
    # The GB typed by hand when ``code_gb`` is CODE_OTHER.
    code_gb_other = StringField(
        _l("GB"), render_kw={"type": "number", "step": 1, "inputmode": "numeric"}
    )
    start = StringField(_l("From"), render_kw={"type": "datetime-local", "step": 60})
    end = StringField(_l("Until"), render_kw={"type": "datetime-local", "step": 60})
    note = TextAreaField(_l("Note"), render_kw={"rows": 2, "maxlength": 500})

    def chosen_model(self) -> str:
        """The model from the list, or the one typed when the list says «Otro»."""
        pick = (self.model_pick.data or "").strip()
        if pick and pick != OTHER:
            return pick
        return (self.model.data or "").strip()

    def memory(self) -> int:
        return _gb(self.memory_gb.data)

    def code_memory(self) -> int:
        if self.code_gb.data == CODE_OTHER:
            return _gb(self.code_gb_other.data)
        return _gb(self.code_gb.data)


def posted_code_gb(data):
    """The GB a notebook's size chooser sent (``code_gb`` and, for
    «Other», ``code_gb_other``), 0 when it is not a number, or None when it
    was not sent."""
    picked = data.get("code_gb")
    if picked is None:
        return None
    if picked == CODE_OTHER:
        return _gb(data.get("code_gb_other"))
    return _gb(picked)


def _gb(value) -> int:
    try:
        return int(str(value or "").strip())
    except ValueError:
        return 0


class ActionForm(FlaskForm):
    """CSRF only, for the cancel, approve and reject buttons."""
