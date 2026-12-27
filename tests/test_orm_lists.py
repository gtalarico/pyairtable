from datetime import datetime, timezone
from unittest import mock

import pytest

from pyairtable.exceptions import ReadonlyFieldError, UnsavedRecordError
from pyairtable.orm import fields as F
from pyairtable.orm.model import Model
from pyairtable.testing import fake_id, fake_meta, fake_record

NOW = datetime.now(timezone.utc).isoformat()


class Fake(Model):
    Meta = fake_meta()
    attachments = F.AttachmentsField("Files")
    readonly_attachments = F.AttachmentsField("Other Files", readonly=True)
    others = F.LinkField["Fake"]("Others", F.LinkSelf)


@pytest.fixture
def mock_upload():
    response = {
        "id": fake_id(),
        "createdTime": NOW,
        "fields": {
            fake_id("fld"): [
                {
                    "id": fake_id("att"),
                    "url": "https://example.com/a.txt",
                    "filename": "a.txt",
                    "type": "text/plain",
                },
            ],
            # Test that, if Airtable's API returns multiple fields (for some reason),
            # we will only use the first field in the "fields" key (not all of them).
            fake_id("fld"): [
                {
                    "id": fake_id("att"),
                    "url": "https://example.com/b.png",
                    "filename": "b.png",
                    "type": "image/png",
                },
            ],
        },
    }
    with mock.patch("pyairtable.Table.upload_attachment", return_value=response) as m:
        yield m


@pytest.mark.parametrize("content", [b"Hello, world!", "Hello, world!"])
def test_attachment_upload(mock_upload, tmp_path, content):
    """
    Test that we can add an attachment to a record.
    """
    fp = tmp_path / "a.txt"
    writer = fp.write_text if isinstance(content, str) else fp.write_bytes
    writer(content)

    record = fake_record()
    instance = Fake.from_record(record)
    instance.attachments.upload(fp)
    assert instance.attachments == [
        {
            "id": mock.ANY,
            "url": "https://example.com/a.txt",
            "filename": "a.txt",
            "type": "text/plain",
        },
    ]

    mock_upload.assert_called_once_with(
        record["id"],
        "Files",
        filename=fp,
        content=None,
        content_type=None,
    )


def test_attachment_upload__readonly(mock_upload):
    """
    Test that calling upload() on a readonly field will raise an exception.
    """
    record = fake_record()
    instance = Fake.from_record(record)
    with pytest.raises(ReadonlyFieldError):
        instance.readonly_attachments.upload("a.txt", content="Hello, world!")


def test_attachment_upload__unsaved_record(mock_upload):
    """
    Test that calling upload() on an unsaved record will not call the API
    and instead raises an exception.
    """
    instance = Fake()
    with pytest.raises(UnsavedRecordError):
        instance.attachments.upload("a.txt", content=b"Hello, world!")
    mock_upload.assert_not_called()


def test_attachment_upload__unsaved_value(mock_upload):
    """
    Test that calling upload() on an attachment list will clobber
    any other unsaved changes made to that field.

    This is not necessarily the most useful side effect, but it's the
    only rational way to deal with the fact that Airtable will return
    the full field value in its response, with no straightforward way
    for us to identify the specific attachment that was uploaded.
    """
    instance = Fake.from_record(fake_record())
    unsaved_url = "https://example.com/unsaved.txt"
    instance.attachments = [{"url": unsaved_url}]
    instance.attachments.upload("b.txt", content="Hello, world!")
    mock_upload.assert_called_once()
    assert len(instance.attachments) == 1
    assert instance.attachments[0]["url"] != unsaved_url


@pytest.mark.parametrize(
    "op,retval,new_value",
    [
        (mock.call.append(4), None, [1, 2, 3, 4]),
        (mock.call.insert(1, 4), None, [1, 4, 2, 3]),
        (mock.call.remove(2), None, [1, 3]),
        (mock.call.clear(), None, []),
        (mock.call.extend([4, 5]), None, [1, 2, 3, 4, 5]),
        (mock.call.pop(), 3, [1, 2]),
        (mock.call.reverse(), None, [3, 2, 1]),
        (mock.call.sort(reverse=True), None, [3, 2, 1]),
        (mock.call.sort(key=lambda n: n % 3), None, [3, 1, 2]),
    ],
)
def test_change_tracking_list(op, retval, new_value):
    """
    Test that ChangeTrackingList performs operations normally
    and records (on the model instance) that the field changed.
    """
    instance = Fake.from_record(fake_record())
    ctl = F.ChangeTrackingList[int]([1, 2, 3], field=Fake.others, model=instance)
    assert not instance._changed.get("Others")

    fn = getattr(ctl, op._mock_parent._mock_name)
    result = fn(*op.args, **op.kwargs)
    assert result == retval
    assert ctl == new_value
    assert instance._changed["Others"] is True


@pytest.mark.parametrize(
    "statement,new_value",
    [
        ("ctl += [4, 5]", [1, 2, 3, 4, 5]),
        ("ctl *= 2", [1, 2, 3, 1, 2, 3]),
    ],
)
def test_change_tracking_list__augmented_assignment(statement, new_value):
    """
    Test that ChangeTrackingList records a change when it is modified
    by ``+=`` or ``*=`` through a variable, not through the model's attribute.
    """
    instance = Fake.from_record(fake_record())
    ctl = F.ChangeTrackingList[int]([1, 2, 3], field=Fake.others, model=instance)
    namespace = {"ctl": ctl}
    exec(statement, {}, namespace)
    assert namespace["ctl"] is ctl
    assert ctl == new_value
    assert instance._changed["Others"] is True
