
(function () {
  /*
   * MRR_CONCURRENT_EDIT_GUARD_V2
   *
   * Tandai hanya kartu risiko yang benar-benar disentuh pengguna.
   * Save pada Risk 2 tidak boleh membuat Risk 1 dianggap ikut berubah.
   */
  function markMonitoringRiskTouched(target) {
    if (!target) {
      return;
    }

    const row = target.closest(".monitoring-risk");
    if (!row || row.classList.contains("empty-form")) {
      return;
    }

    const marker = row.querySelector(
      'input.mrr-row-touched[name$="-_row_touched"]'
    );

    if (marker) {
      marker.value = "1";
    }
  }

  function isMonitoringEditableField(target) {
    if (!target || !target.matches("input, select, textarea")) {
      return false;
    }

    if (!target.closest(".monitoring-inline-group")) {
      return false;
    }

    /*
     * Hidden management/version fields bukan input user.
     */
    if (target.matches('input[type="hidden"]')) {
      return false;
    }

    return true;
  }

  document.addEventListener(
    "input",
    function (event) {
      if (isMonitoringEditableField(event.target)) {
        markMonitoringRiskTouched(event.target);
      }
    },
    true
  );

  document.addEventListener(
    "change",
    function (event) {
      if (isMonitoringEditableField(event.target)) {
        markMonitoringRiskTouched(event.target);
      }
    },
    true
  );

  /*
   * Beberapa widget seperti "Pilih Semua/Kosongkan Semua" mengubah
   * checkbox melalui JavaScript. Klik tombolnya juga menandai row dirty.
   */
  document.addEventListener(
    "click",
    function (event) {
      const button = event.target.closest(
        ".monitoring-inline-group .monitoring-risk button"
      );

      if (
        button
        && !button.classList.contains("pairing-review-open")
        && !button.classList.contains("pairing-state-action")
      ) {
        markMonitoringRiskTouched(button);
      }
    },
    true
  );

  function findMonitoringTarget(details, fieldName) {
    if (!details || !fieldName) {
      return null;
    }

    /*
     * 1. Cari input berdasarkan atribut name.
     *    Ini paling stabil untuk Django formset:
     *    items-0-realisasi_skala_dampak, dst.
     */
    let target = details.querySelector(
      '[name$="-' + fieldName + '"]'
    );

    if (target) {
      return target;
    }

    /*
     * 2. Fallback ke pola id Django.
     */
    target = details.querySelector(
      '[id$="-' + fieldName + '"]'
    );

    if (target) {
      return target;
    }

    /*
     * 3. Django admin biasanya memberi class:
     *    .field-realisasi_skala_dampak
     */
    target = details.querySelector(
      '.field-' + fieldName
    );

    if (target) {
      return target;
    }

    /*
     * 4. Fallback jika field berada di form-row.
     */
    return details.querySelector(
      '.form-row.field-' + fieldName
    );
  }

  document.addEventListener("click", function (event) {
    const link = event.target.closest(
      "a.monitoring-fill-link"
    );

    if (!link) {
      return;
    }

    event.preventDefault();
    event.stopPropagation();

    const fieldName = link.dataset.field;
    const details = link.closest(
      "details.monitoring-risk-details"
    );

    if (!details || !fieldName) {
      return;
    }

    /*
     * Pastikan kartu Risiko terbuka.
     */
    details.open = true;

    requestAnimationFrame(function () {
      const target = findMonitoringTarget(
        details,
        fieldName
      );

      if (!target) {
        console.warn(
          "Field monitoring tidak ditemukan:",
          fieldName,
          details
        );
        return;
      }

      /*
       * Scroll ke container field agar label + input terlihat.
       */
      const row =
        target.closest(".form-row") ||
        target.closest(".fieldBox") ||
        target.closest("fieldset") ||
        target;

      row.scrollIntoView({
        behavior: "smooth",
        block: "center"
      });

      /*
       * Beri tanda visual sementara.
       */
      row.classList.add(
        "monitoring-field-highlight"
      );

      window.setTimeout(function () {
        row.classList.remove(
          "monitoring-field-highlight"
        );
      }, 2200);

      /*
       * Fokus hanya bila target memang elemen input.
       */
      if (
        target.matches(
          "input, select, textarea, button"
        )
      ) {
        window.setTimeout(function () {
          try {
            target.focus({
              preventScroll: true
            });
          } catch (e) {
            target.focus();
          }
        }, 350);
      }
    });
  });
})();
