from flask import render_template
from splent_io.splent_feature_reservations import reservations_bp


@reservations_bp.route("/reservations", methods=["GET"])
def index():
    return render_template("reservations/index.html")
