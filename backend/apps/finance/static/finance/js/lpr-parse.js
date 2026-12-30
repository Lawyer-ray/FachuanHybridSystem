/* LPR 利息计算器智能粘贴解析器（ES5 / classic script，同时兼容 node require） */
function parseInterestClaimText(text) {
  var warnings = [];
  var result = {
    principal: null,
    start_date: null,
    end_date: null,
    rate_mode: null,
    rate_type: null,
    multiplier: null,
    custom_rate_unit: null,
    custom_rate_value: null,
    year_days: null,
    matched: {
      principal: false,
      start_date: false,
      end_date: false,
      rate: false
    },
    warnings: warnings
  };

  function formatDate(year, month, day) {
    var y = parseInt(year, 10);
    var m = parseInt(month, 10);
    var d = parseInt(day, 10);
    if (isNaN(y) || isNaN(m) || isNaN(d)) return null;
    if (m < 1 || m > 12 || d < 1 || d > 31) return null;
    var check = new Date(y, m - 1, d);
    if (check.getFullYear() !== y || check.getMonth() !== m - 1 || check.getDate() !== d) {
      return null;
    }
    var mm = m < 10 ? '0' + m : '' + m;
    var dd = d < 10 ? '0' + d : '' + d;
    return y + '-' + mm + '-' + dd;
  }

  function parseRateNumber(token) {
    var raw = String(token == null ? '' : token).replace(/[,\s，]/g, '');
    if (!raw) return null;
    if (/^[0-9]+(?:\.[0-9]+)?$/.test(raw)) return Number(raw);
    var digits = {
      '零': 0,
      '一': 1,
      '二': 2,
      '三': 3,
      '四': 4,
      '五': 5,
      '六': 6,
      '七': 7,
      '八': 8,
      '九': 9
    };
    var tenIdx = raw.indexOf('十');
    if (tenIdx !== -1) {
      var left = raw.slice(0, tenIdx);
      var right = raw.slice(tenIdx + 1);
      var tens = left === '' ? 1 : digits[left];
      var ones = right === '' ? 0 : digits[right];
      if (
        typeof tens === 'number' &&
        typeof ones === 'number' &&
        tens >= 1 && tens <= 9 &&
        ones >= 0 && ones <= 9
      ) {
        return tens * 10 + ones;
      }
      return null;
    }
    if (raw.length === 1 && Object.prototype.hasOwnProperty.call(digits, raw)) {
      return digits[raw];
    }
    return null;
  }

  try {
    var source = typeof text === 'string' ? text : (text == null ? '' : String(text));

    // 1. 本金
    var principalMatch = source.match(
      /以\s*(?:人民币)?\s*([0-9][0-9,，]*(?:\.[0-9]+)?)\s*元\s*为基数/
    );
    if (!principalMatch) {
      principalMatch = source.match(
        /本金\s*(?:人民币)?\s*([0-9][0-9,，]*(?:\.[0-9]+)?)/
      );
    }
    if (principalMatch) {
      var principalRaw = principalMatch[1].replace(/[,，]/g, '');
      var principalNum = Number(principalRaw);
      if (isFinite(principalNum)) {
        result.principal = principalNum.toFixed(2);
        result.matched.principal = true;
      }
    }
    if (!result.matched.principal) {
      warnings.push('未识别到本金金额，请手动填写');
    }

    // 2. 起始日期
    var startMatch = source.match(
      /自\s*(\d{4})\s*[年\/\-.]\s*(\d{1,2})\s*[月\/\-.]\s*(\d{1,2})\s*日?\s*起/
    );
    if (startMatch) {
      result.start_date = formatDate(startMatch[1], startMatch[2], startMatch[3]);
      if (result.start_date) {
        result.matched.start_date = true;
      }
    }
    if (!result.matched.start_date) {
      warnings.push('未识别到起始日期，请手动填写');
    }

    // 3. 结束日期
    var endMatch = source.match(
      /暂计至\s*(\d{4})\s*[年\/\-.]\s*(\d{1,2})\s*[月\/\-.]\s*(\d{1,2})\s*日?\s*止?/
    );
    if (!endMatch) {
      endMatch = source.match(
        /(?:暂计)?至\s*(\d{4})\s*[年\/\-.]\s*(\d{1,2})\s*[月\/\-.]\s*(\d{1,2})\s*日?\s*止?/
      );
    }
    if (endMatch) {
      result.end_date = formatDate(endMatch[1], endMatch[2], endMatch[3]);
      if (result.end_date) {
        result.matched.end_date = true;
      }
    }
    if (!result.matched.end_date) {
      var openEndMatch = source.match(/至\s*(?:实际清偿之日|还清之日|实际给付之日)/);
      if (openEndMatch) {
        var today = new Date();
        result.end_date = formatDate(
          today.getFullYear(),
          today.getMonth() + 1,
          today.getDate()
        );
        if (result.end_date) {
          result.matched.end_date = true;
          warnings.push('未写暂计截止日，已按今天作为结束日期');
        }
      }
    }
    if (!result.matched.end_date) {
      warnings.push('未识别到结束日期，请手动填写');
    }

    // 4. 利率（优先级：迟延履行 → LPR → 日万分之 → 年利率）
    if (/迟延履行/.test(source) && /(?:加倍|债务利息)/.test(source)) {
      result.rate_mode = 'delay';
      result.matched.rate = true;
    } else {
      var lprMatch = source.match(
        /(一年期|五年期(?:以上)?|1年期)?\s*(?:贷款市场报价利率|LPR)/i
      );
      if (lprMatch) {
        result.rate_mode = 'lpr';
        result.rate_type =
          lprMatch[1] && lprMatch[1].indexOf('五年期') === 0 ? '5y' : '1y';
        result.multiplier = 1;
        var multMatch = source.match(
          /(?:LPR|贷款市场报价利率)[^0-9]{0,10}(\d+(?:\.\d+)?)\s*倍/i
        );
        if (!multMatch) {
          multMatch = source.match(/的\s*(\d+(?:\.\d+)?)\s*倍/);
        }
        if (multMatch) {
          var multNum = Number(multMatch[1]);
          if (isFinite(multNum) && multNum > 0) {
            result.multiplier = multNum;
          }
        }
        result.matched.rate = true;
      } else {
        var permyriadMatch = source.match(
          /(?:按日|每日|按)\s*万分之\s*([零一二三四五六七八九十\d.]+)/
        );
        if (permyriadMatch) {
          var permyriadValue = parseRateNumber(permyriadMatch[1]);
          if (permyriadValue !== null) {
            result.rate_mode = 'custom';
            result.custom_rate_unit = 'permyriad';
            result.custom_rate_value = permyriadValue;
            result.matched.rate = true;
          }
        }
        if (!result.matched.rate) {
          var annualMatch = source.match(/(?:按)?年利率\s*([\d.]+)\s*%/);
          if (!annualMatch) {
            annualMatch = source.match(/百分之([\d.]+)/);
          }
          if (annualMatch) {
            var annualValue = Number(annualMatch[1]);
            if (isFinite(annualValue)) {
              result.rate_mode = 'custom';
              result.custom_rate_unit = 'percent';
              result.custom_rate_value = annualValue;
              result.matched.rate = true;
            }
          }
        }
      }
    }
    if (!result.matched.rate) {
      warnings.push('未识别利率，请手动选择');
    }

    // 5. 年天数（可选）
    if (/365\s*天/.test(source)) {
      result.year_days = 365;
    } else if (/360\s*天/.test(source)) {
      result.year_days = 360;
    }
  } catch (e) {
    warnings.push('文本解析失败，请手动填写');
  }

  return result;
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = { parseInterestClaimText: parseInterestClaimText };
}
if (typeof window !== 'undefined') {
  window.parseInterestClaimText = parseInterestClaimText;
}
