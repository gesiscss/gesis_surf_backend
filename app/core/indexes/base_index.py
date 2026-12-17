"""
Base index for all indexes
"""

from datetime import datetime, timezone

from elasticsearch import BadRequestError
from elasticsearch_dsl import Date, Document, Keyword


class BaseIndex(Document):
    """
    Base index for all indexes
    """

    created_at = Date()
    updated_at = Date()
    domain_session_id = Keyword()
    user_id = Keyword()
    link_status = Keyword()

    class Index:
        """
        Default settings for all indexes
        """

        # Default settings; can be overridden in subclasses
        settings = {"number_of_shards": 1, "number_of_replicas": 0}

    @classmethod
    def get_time_based_index_name(cls, date_obj=None) -> str:
        """
        Generate a time-based index name based on the current date.
        Format: base_index_YYYY_MM
        """

        if date_obj is None:
            date_obj = datetime.now(timezone.utc)

        # pylint: disable=protected-access
        base_name = cls._index._name
        year_month = date_obj.strftime("%Y_%m")

        return f"{base_name}_{year_month}"

    @classmethod
    def get_current_index(cls) -> str:
        """
        Get the current time-based index name.
        """

        return cls.get_time_based_index_name()

    @classmethod
    def create_current_month_index(cls) -> str:
        """
        Create the index for the current month if it doesn't exist.
        """

        current_index_name = cls.get_current_index()
        cls.ensure_monthly_index(current_index_name, update_mapping=True)
        return current_index_name

    @classmethod
    def ensure_monthly_index(cls, index_name, using=None, update_mapping=False):
        """Create a mapped index before the first write, including concurrent writes."""
        index = cls._index.clone(name=index_name)  # pylint: disable=protected-access
        if index.exists(using=using):
            if update_mapping:
                index.put_mapping(using=using)
            return

        try:
            index.create(using=using)
        except BadRequestError as error:
            details = (
                error.body.get("error", {}) if isinstance(error.body, dict) else {}
            )
            if (
                not isinstance(details, dict)
                or details.get("type") != "resource_already_exists_exception"
            ):
                raise
            if update_mapping:
                index.put_mapping(using=using)

    # pylint: disable=too-many-arguments
    def save(
        self,
        using=None,
        index=None,
        validate=True,
        skip_empty=True,
        return_doc_meta=False,
        **kwargs,
    ) -> str:
        """
        Override save to set timestamps.
        """
        now = datetime.now(timezone.utc)

        if not self.created_at:
            self.created_at = now  # type: ignore[assignment]
        self.updated_at = now  # type: ignore[assignment]

        if index is None:
            index = self.get_current_index()
            self.ensure_monthly_index(index, using=using)

        return super().save(
            using=using,
            index=index,
            validate=validate,
            skip_empty=skip_empty,
            return_doc_meta=return_doc_meta,
            **kwargs,
        )
