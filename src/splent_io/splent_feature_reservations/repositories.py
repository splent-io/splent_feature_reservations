from splent_io.splent_feature_reservations.models import Reservations
from splent_framework.repositories.BaseRepository import BaseRepository


class ReservationsRepository(BaseRepository):
    def __init__(self):
        super().__init__(Reservations)
