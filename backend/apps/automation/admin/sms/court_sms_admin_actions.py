"""
法院短信 Admin 操作和功能视图

包含管理操作、案件指定、搜索、重试等功能视图.
"""

from __future__ import annotations

import logging
from typing import Any, cast

from django.contrib import admin, messages
from django.db import transaction
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse

from apps.automation.models import CourtSMS, CourtSMSStatus
from apps.core.exceptions import NotFoundError, ValidationException

logger = logging.getLogger("apps.automation")


def _get_court_sms_service() -> Any:
    """获取法院短信服务实例(工厂函数)"""
    from apps.core.interfaces import ServiceLocator

    return ServiceLocator.get_court_sms_service()


def _get_case_service() -> Any:
    """获取案件服务实例(工厂函数)"""
    from apps.core.interfaces import ServiceLocator

    return ServiceLocator.get_case_service()


class CourtSMSAdminActions:  # pragma: no cover
    """法院短信 Admin 操作混入类"""

    # 自定义操作
    actions: list[str] = []

    @admin.action(description="🔄 重新处理选中的短信")
    def retry_processing_action(self, request: HttpRequest, queryset: QuerySet[CourtSMS]) -> None:  # pragma: no cover
        """重新处理操作"""
        service = _get_court_sms_service()
        success_count = 0
        error_count = 0

        for sms in queryset:
            try:
                service.retry_processing(sms.id)
                success_count += 1
                logger.info("管理员重新处理短信: SMS ID=%s, User=%s", sms.id, request.user)
            except Exception as e:
                error_count += 1
                logger.error("管理员重新处理短信失败: SMS ID=%s, 错误: %s", sms.id, e)

        if success_count > 0:
            messages.success(request, f"成功重新处理 {success_count} 条短信")
        if error_count > 0:
            messages.error(request, f"重新处理失败 {error_count} 条短信")

    def submit_sms_view(self, request: HttpRequest) -> HttpResponse:  # pragma: no cover
        """短信提交页面"""
        if request.method == "POST":
            content = request.POST.get("content", "").strip()
            received_at = request.POST.get("received_at")
            from django.utils.dateparse import parse_datetime

            parsed_received_at = parse_datetime(received_at) if received_at else None

            if not content:
                messages.error(request, "短信内容不能为空")
            elif received_at and parsed_received_at is None:
                messages.error(request, "接收时间格式无效")
            else:
                try:
                    service = _get_court_sms_service()
                    from django.utils import timezone

                    from apps.automation.services.sms.court_sms_delivery_dedup import build_lookup_keys

                    effective_received_at = parsed_received_at or timezone.now()
                    is_duplicate = CourtSMS.objects.filter(
                        delivery_event_key__in=build_lookup_keys(content, effective_received_at)
                    ).exists()

                    sms = service.submit_sms(content, parsed_received_at, created_by=request.user)
                    if is_duplicate:
                        messages.success(request, f"相同短信已存在，未重复提交，记录ID: {sms.id}")
                    else:
                        messages.success(request, f"短信提交成功!记录ID: {sms.id}")
                    logger.info("管理员提交短信: SMS ID=%s, User=%s", sms.id, request.user)

                    return HttpResponseRedirect(reverse("admin:automation_courtsms_change", args=[cast(int, sms.id)]))

                except Exception as e:
                    messages.error(request, f"提交失败: {e!s}")
                    logger.error("管理员提交短信失败: User=%s, 错误: %s", request.user, e)

        recent_sms = CourtSMS.objects.order_by("-created_at")[:10]

        context: dict[str, Any] = {
            "title": "提交法院短信",
            "recent_sms": recent_sms,
            "opts": self.model._meta,  # type: ignore[attr-defined]
            "has_view_permission": True,
        }

        return render(request, "admin/automation/courtsms/submit_sms.html", context)

    def _get_suggested_cases(self, sms: CourtSMS, case_service: Any, sms_id: int) -> list[Any]:  # pragma: no cover
        """获取推荐案件"""
        suggested_cases: list[Any] = []
        try:
            if sms.party_names:
                for party_name in sms.party_names:
                    if party_name.strip():
                        suggested_cases.extend(case_service.search_cases_by_party_internal([party_name.strip()])[:5])
            if sms.case_numbers:
                for case_number in sms.case_numbers:
                    if case_number.strip():
                        suggested_cases.extend(
                            case_service.search_cases_by_case_number_internal(case_number.strip())[:5]
                        )
            seen_ids: set[int] = set()
            unique: list[Any] = []
            for case in suggested_cases:
                if hasattr(case, "id") and cast(int, case.id) not in seen_ids:
                    seen_ids.add(cast(int, case.id))
                    unique.append(case)
            return unique[:10]
        except Exception as e:
            logger.warning("获取推荐案件失败: SMS ID=%s, 错误: %s", sms_id, e)
            return []

    def _format_case_for_template(self, case_dto: Any) -> dict[str, Any]:  # pragma: no cover
        """将 CaseDTO 转换为模板可用的格式（prefetch 已在调用方完成）"""
        try:
            # 优先使用已 prefetch 的 ORM 对象（来自 _prefetch_suggested_cases）
            if hasattr(case_dto, "case_numbers") and hasattr(case_dto, "parties"):
                return {
                    "id": case_dto.id,
                    "name": case_dto.name,
                    "created_at": case_dto.created_at,
                    "case_numbers": case_dto.case_numbers.all(),
                    "parties": case_dto.parties.all(),
                }
            # fallback：逐个查询（仅在 DTO 不是 ORM 对象时）
            from apps.cases.models import Case

            case = Case.objects.prefetch_related("case_numbers", "parties__client").get(id=case_dto.id)
            return {
                "id": case.id,
                "name": case.name,
                "created_at": case.created_at,
                "case_numbers": case.case_numbers.all(),
                "parties": case.parties.all(),
            }
        except Exception as e:
            logger.warning("格式化案件数据失败: Case ID=%s, 错误: %s", case_dto.id, e)
            return {
                "id": case_dto.id,
                "name": case_dto.name,
                "created_at": None,
                "case_numbers": [],
                "parties": [],
            }

    def assign_case_view(self, request: HttpRequest, sms_id: int) -> HttpResponse:  # pragma: no cover
        """手动指定案件页面"""
        sms = get_object_or_404(CourtSMS, id=sms_id)

        if request.method == "POST":
            case_id = request.POST.get("case_id")
            if not case_id:
                messages.error(request, "请选择一个案件")
            else:
                try:
                    service = _get_court_sms_service()
                    service.assign_case(sms_id, int(case_id))
                    messages.success(request, "案件指定成功!已触发文书重命名和推送通知流程")
                    logger.info("管理员手动指定案件: SMS ID=%s, Case ID=%s, User=%s", sms_id, case_id, request.user)
                    return HttpResponseRedirect(reverse("admin:automation_courtsms_change", args=[sms_id]))
                except (TypeError, ValueError, ValidationException, NotFoundError) as e:
                    messages.error(request, f"指定案件失败: {e!s}")
                    logger.error("管理员手动指定案件失败: SMS ID=%s, Case ID=%s, 错误: %s", sms_id, case_id, e)

        case_service = _get_case_service()
        suggested_cases = self._get_suggested_cases(sms, case_service, sms_id)

        # 批量 prefetch case_numbers 和 parties，避免模板 N+1
        if suggested_cases:
            from apps.cases.models import Case

            case_ids = [c.id for c in suggested_cases if hasattr(c, "id")]
            prefetched = {
                c.id: c
                for c in Case.objects.prefetch_related("case_numbers", "parties__client").filter(id__in=case_ids)
            }
            suggested_cases = [prefetched.get(c.id, c) for c in suggested_cases]

        context: dict[str, Any] = {
            "title": f"为短信 #{sms_id} 指定案件",
            "sms": sms,
            "suggested_cases": [self._format_case_for_template(c) for c in suggested_cases],
            "recent_cases": [],
            "opts": self.model._meta,  # type: ignore[attr-defined]
            "has_view_permission": True,
        }
        return render(request, "admin/automation/courtsms/assign_case.html", context)

    def search_cases_ajax(self, request: HttpRequest, sms_id: int) -> JsonResponse:  # pragma: no cover
        """AJAX 案件搜索接口"""
        if request.method != "GET":
            return JsonResponse({"error": "只支持 GET 请求"}, status=405)

        search_term = request.GET.get("q", "").strip()
        if not search_term:
            return JsonResponse({"cases": []})

        try:
            case_service = _get_case_service()

            found_cases: list[Any] = []

            party_cases = case_service.search_cases_by_party_internal([search_term])[:10]
            found_cases.extend(party_cases)

            # 搜索框保持宽松模糊匹配（名称/当事人/案号 icontains）；
            # search_cases_by_case_number_internal 已收紧为精确等值匹配，
            # 仅供短信/文书自动绑定链路使用，不再适合人工搜索
            keyword_cases = case_service.search_cases_internal(search_term)[:10]
            found_cases.extend(keyword_cases)

            seen_ids: set[int] = set()
            unique_cases: list[Any] = []
            for case in found_cases:
                if hasattr(case, "id") and cast(int, case.id) not in seen_ids:
                    seen_ids.add(cast(int, case.id))
                    unique_cases.append(case)

            unique_cases = unique_cases[:15]

            cases_data: list[dict[str, Any]] = []
            for case_dto in unique_cases:
                try:
                    case_detail = case_service.get_case_detail_internal(cast(int, case_dto.id))

                    case_numbers: list[Any] = getattr(case_detail, "case_numbers", [])
                    parties: list[Any] = getattr(case_detail, "parties", [])

                    cases_data.append(
                        {
                            "id": cast(int, case_detail.id),
                            "name": case_detail.name,
                            "case_numbers": case_numbers if isinstance(case_numbers, list) else [],
                            "parties": parties if isinstance(parties, list) else [],
                            "created_at": (
                                cast(Any, case_detail.created_at).strftime("%Y-%m-%d %H:%M")
                                if cast(Any, case_detail.created_at)
                                else ""
                            ),
                        }
                    )
                except Exception as e:
                    logger.warning("格式化案件数据失败: Case ID=%s, 错误: %s", case_dto.id, e)
                    continue

            return JsonResponse({"cases": cases_data})

        except Exception as e:
            logger.error("AJAX 搜索案件失败: SMS ID=%s, 搜索词=%s, 错误: %s", sms_id, search_term, e)
            return JsonResponse({"error": "搜索失败,请重试"}, status=500)

    def recommendations_ajax(self, request: HttpRequest, sms_id: int) -> JsonResponse:  # pragma: no cover
        """AJAX 推荐关联案件接口（聚合搜索）"""
        if request.method != "GET":
            return JsonResponse({"error": "只支持 GET 请求"}, status=405)

        sms = get_object_or_404(CourtSMS, id=sms_id)

        try:
            from apps.automation.services.sms.court_sms_recommendation_service import CourtSMSRecommendationService

            results = CourtSMSRecommendationService().get_recommendations(
                sms,
                user=request.user,
                org_access=getattr(request, "org_access", None),
                perm_open_access=bool(getattr(request, "perm_open_access", False)),
            )

            return JsonResponse(
                {
                    "recommendations": [
                        {
                            "id": r.case_id,
                            "name": r.case_name,
                            "score": r.score,
                            "reasons": r.reasons,
                            "case_numbers": r.case_numbers,
                            "parties": r.parties,
                            "court_names": r.court_names,
                            "status": r.status,
                        }
                        for r in results
                    ]
                }
            )

        except Exception as e:
            logger.error("AJAX 推荐关联案件失败: SMS ID=%s, 错误: %s", sms_id, e)
            return JsonResponse({"error": "推荐查询失败,请重试"}, status=500)

    def retry_single_sms_view(self, request: HttpRequest, sms_id: int) -> HttpResponse:  # pragma: no cover
        """单个短信重新处理"""
        get_object_or_404(CourtSMS, id=sms_id)

        try:
            service = _get_court_sms_service()
            service.retry_processing(sms_id)

            messages.success(request, f"短信 #{sms_id} 重新处理成功!")
            logger.info("管理员重新处理单个短信: SMS ID=%s, User=%s", sms_id, request.user)

        except Exception as e:
            messages.error(request, f"重新处理失败: {e!s}")
            logger.error("管理员重新处理单个短信失败: SMS ID=%s, 错误: %s", sms_id, e)

        return HttpResponseRedirect(reverse("admin:automation_courtsms_change", args=[sms_id]))

    def save_model(self, request: HttpRequest, obj: CourtSMS, form: Any, change: bool) -> None:  # pragma: no cover
        """保存模型时的处理"""
        if not change:
            if not obj.received_at:
                from django.utils import timezone

                obj.received_at = timezone.now()
            creator_id = getattr(request.user, "pk", None)
            if obj.created_by_id is None and isinstance(creator_id, int):
                obj.created_by_id = creator_id

            raw_tail6 = str(form.cleaned_data.get("sfdw_phone_tail6", "") or "").strip()
            sfdw_phone_tail6 = "".join(ch for ch in raw_tail6 if ch.isdigit())[-6:]

            super().save_model(request, obj, form, change)  # type: ignore[misc]

            try:
                from apps.core.tasking import submit_task

                process_options: dict[str, Any] = {}
                if sfdw_phone_tail6:
                    process_options["sfdw_phone_tail6"] = sfdw_phone_tail6

                task_id = submit_task(
                    "apps.automation.workers.court_sms_tasks.process_sms",
                    obj.id,
                    process_options,
                    task_name=f"court_sms_processing_{obj.id}",
                )

                messages.success(request, f"短信已保存并开始处理!记录ID: {obj.id}")
                logger.info(
                    "管理员添加短信并触发处理: SMS ID=%s, Task ID=%s, 用户手填后6位=%s, User=%s",
                    obj.id,
                    task_id,
                    bool(sfdw_phone_tail6),
                    request.user,
                )

            except Exception as e:
                messages.warning(request, f"短信已保存,但处理任务启动失败: {e!s}")
                logger.error("管理员添加短信后处理任务启动失败: SMS ID=%s, 错误: %s", obj.id, e)
        else:
            previous_sms = CourtSMS.objects.filter(id=obj.id).only("status", "case_id").first()
            previous_status = previous_sms.status if previous_sms else None
            previous_case_id = previous_sms.case_id if previous_sms else None
            new_case_id = obj.case_id

            should_continue_sms_flow = (
                previous_status == CourtSMSStatus.PENDING_MANUAL and not previous_case_id and bool(new_case_id)
            )

            with transaction.atomic():
                super().save_model(request, obj, form, change)  # type: ignore[misc]

                if should_continue_sms_flow:
                    try:
                        service = _get_court_sms_service()
                        service.assign_case(obj.id, cast(int, new_case_id))
                    except (ValidationException, NotFoundError, ValueError) as e:
                        # assign_case 失败必须回滚上面的 case_id 写入，避免半绑定状态
                        transaction.set_rollback(True)
                        messages.error(request, f"绑定案件后继续流程失败: {e!s}")
                        logger.error(
                            "详情页绑定案件后继续流程失败: SMS ID=%s, Case ID=%s, 错误: %s",
                            obj.id,
                            new_case_id,
                            e,
                        )
                    else:
                        messages.success(request, f"短信 #{obj.id} 已绑定案件并继续后续流程")
                        logger.info(
                            "详情页手动绑定案件并继续流程: SMS ID=%s, Case ID=%s, User=%s",
                            obj.id,
                            new_case_id,
                            request.user,
                        )
