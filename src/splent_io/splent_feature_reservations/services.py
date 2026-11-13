from splent_io.splent_feature_reservations.repositories import ReservationsRepository
from splent_framework.services.BaseService import BaseService


class ReservationsService(BaseService):
    def __init__(self):
        super().__init__(ReservationsRepository())
