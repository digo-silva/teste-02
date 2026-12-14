class BotoCoreError(Exception):
    pass


class EndpointConnectionError(BotoCoreError):
    pass


class ClientError(Exception):
    def __init__(self, error_response, operation_name):
        self.response = error_response
        self.operation_name = operation_name
        super().__init__(f"{error_response.get('Error', {}).get('Code')}: {operation_name}")
