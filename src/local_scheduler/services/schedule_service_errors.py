class LockedAssignmentError(ValueError):
    pass


class BaseVersionChangedError(ValueError):
    pass


class PublicationStateChangedError(ValueError):
    pass


class RequestDecisionChangedError(ValueError):
    pass


class AdjustmentRequestChangedError(ValueError):
    pass
