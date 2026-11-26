"""Checks for matching and threshold selection, independent of model accuracy."""
import pytest

from evaluate_person import labels, match, metric, missed_reason, select_validation_threshold, summary


def prediction(score, box=(0, 0, 10, 10)):
    return dict(confidence=score, bbox=list(box))


def test_matching_never_reuses_ground_truth_and_respects_threshold():
    matched, false_positives, missed = match([[0, 0, 10, 10]], [prediction(.9), prediction(.8), prediction(.2)], .25)
    assert len(matched) == 1 and len(false_positives) == 1 and not missed
    assert matched[0]['confidence'] == .9


def test_matching_is_geometric_not_only_class_or_count():
    matched, fp, fn = match([[0, 0, 10, 10]], [prediction(.9, [20, 20, 30, 30])], .25)
    assert not matched and len(fp) == len(fn) == 1


def test_no_ground_truth_does_not_invent_recall():
    result = metric(0, 0, 0)
    assert result['precision'] is None and result['recall'] is None and result['f1'] is None


def test_fp_on_negative_images_is_counted_without_claiming_spoken_warnings():
    result = summary([dict(width=100, person_gt=[], person_predictions=[prediction(.9, [40, 0, 60, 100])])], .6)
    assert result['fp'] == result['central_fp_objects'] == 1
    assert result['false_warning_count'] is None


def test_predeclared_selection_rejects_uncontrolled_false_positives():
    baseline = dict(threshold=.6, precision=.9, recall=.6, fp_per_image=.01)
    too_noisy = dict(threshold=.25, precision=.8, recall=.99, fp_per_image=.10)
    improvement = dict(threshold=.5, precision=.89, recall=.7, fp_per_image=.019)
    assert select_validation_threshold([baseline, too_noisy, improvement]) == .5
    assert select_validation_threshold([baseline, too_noisy]) == .6


def test_labels_accept_yolo_boxes_and_polygon_envelopes():
    box = labels(b'3 .5 .5 .2 .4\n', 100, 200)[0]
    polygon = labels(b'3 .4 .3 .6 .3 .6 .7 .4 .7\n', 100, 200)[0]
    assert box[0] == polygon[0] == 3
    assert box[1] == pytest.approx(polygon[1])


def test_labels_reject_bad_shape_and_nonfinite_coordinates():
    with pytest.raises(ValueError):
        labels(b'3 .5 .5 .2\n', 100, 100)
    with pytest.raises(ValueError):
        labels(b'3 nan .5 .2 .4\n', 100, 100)


def test_missed_record_distinguishes_safety_threshold_and_nms():
    record = dict(person_gt=[[0, 0, 10, 10]], person_predictions=[prediction(.45)], decisions=[])
    assert missed_reason(record, 0, .6)[0] == 'SAFETY_CONFIDENCE_GATE'
    record['person_predictions'] = []
    record['decisions'] = [dict(class_id=3, confidence=.45, reason='NMS', candidate_index=7, bbox=[0, 0, 10, 10])]
    assert missed_reason(record, 0, .6)[0] == 'POSTPROCESS_NMS'
