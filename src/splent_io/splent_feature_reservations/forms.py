from flask_wtf import FlaskForm
from wtforms import SubmitField


class SplentFeatureReservationsForm(FlaskForm):
    submit = SubmitField("Save splent_feature_reservations")
