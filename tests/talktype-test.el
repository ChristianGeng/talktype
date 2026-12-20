;;; talktype-test.el --- ERT tests for talktype.el -*- lexical-binding: t; -*-

;; emacs --batch -Q -L . -l tests/talktype-test.el -f ert-run-tests-batch-and-exit

;;; Code:

(require 'cl-lib)
(require 'ert)
(require 'talktype)

(defmacro talktype-test--in-buffer (content &rest body)
  "Run BODY with a fresh buffer holding CONTENT in the selected window.
Point is at the end of CONTENT."
  (declare (indent 1))
  `(let ((buffer (generate-new-buffer "*talktype-test*")))
     (unwind-protect
         (progn
           (set-window-buffer (selected-window) buffer)
           (with-current-buffer buffer
             (buffer-enable-undo)
             (insert ,content)
             (undo-boundary)
             ,@body))
       (talktype-end)
       (setq talktype--last nil)
       (talktype--mode-line-hide)
       (kill-buffer buffer))))

(defun talktype-test--undo-once ()
  "Undo one step in the current buffer, as one `undo' would."
  (undo-boundary)
  (let ((list buffer-undo-list))
    (when (null (car list))
      (setq list (cdr list)))
    (primitive-undo 1 list)))

(ert-deftest talktype-test-appends-at-point-and-keeps-text-on-end ()
  (talktype-test--in-buffer "Hallo "
    (talktype-begin)
    (talktype-append "Welt,")
    (talktype-append " wie geht's?")
    (should (equal (buffer-string) "Hallo Welt, wie geht's?"))
    (should (eq (get-char-property 7 'face) 'talktype-provisional))
    (talktype-end)
    (should (equal (buffer-string) "Hallo Welt, wie geht's?"))
    (should-not (get-char-property 7 'face))
    (should-not talktype--overlay)))

(ert-deftest talktype-test-inserts-special-characters-literally ()
  (let ((text " \"quoted\" back\\slash (progn (kill-emacs)) Grüße ß €\nzweite Zeile"))
    (talktype-test--in-buffer "x"
      (talktype-begin)
      (talktype-append text)
      (talktype-end)
      (should (equal (buffer-string) (concat "x" text))))))

(ert-deftest talktype-test-one-undo-removes-the-whole-dictation ()
  (talktype-test--in-buffer "Hallo"
    (talktype-begin)
    (dolist (words '(" eins" " zwei" " drei"))
      (talktype-append words)
      ;; Commands and undo timers put boundaries between the server calls.
      (undo-boundary))
    (talktype-replace-region " eins zwei drei.")
    (undo-boundary)
    (talktype-end)
    (should (equal (buffer-string) "Hallo eins zwei drei."))
    (talktype-test--undo-once)
    (should (equal (buffer-string) "Hallo"))))

;; Amalgamating would make the dictation's undo take the typed "!" along.
(ert-deftest talktype-test-undo-keeps-edits-typed-during-the-dictation ()
  (talktype-test--in-buffer "Hallo"
    (talktype-begin)
    (talktype-append " eins")
    (undo-boundary)
    (save-excursion
      (goto-char (point-min))
      (insert "!"))
    (undo-boundary)
    (talktype-append " zwei")
    (talktype-end)
    (should (equal (buffer-string) "!Hallo eins zwei"))
    (talktype-test--undo-once)
    (should (equal (buffer-string) "!Hallo eins"))))

(ert-deftest talktype-test-point-follows-only-from-the-region-end ()
  (talktype-test--in-buffer "Anfang Ende"
    (goto-char 7)
    (talktype-begin)
    (talktype-append " Mitte")
    (should (= (point) 13))
    (goto-char (point-min))
    (talktype-append " und mehr")
    (should (= (point) (point-min)))
    (talktype-end)
    (should (equal (buffer-string) "Anfang Mitte und mehr Ende"))))

(ert-deftest talktype-test-keeps-the-mark-active ()
  (talktype-test--in-buffer "markiert"
    (let ((transient-mark-mode t))
      (push-mark (point-min) t t)
      (setq deactivate-mark nil)
      (talktype-begin)
      (talktype-append " dazu")
      (should-not deactivate-mark)
      (should (region-active-p))
      (should (= (mark) (point-min))))))

(ert-deftest talktype-test-replace-region-replaces-only-the-dictation ()
  (talktype-test--in-buffer "Vorher "
    (talktype-begin)
    (talktype-append "falsch erkannt")
    (talktype-replace-region "richtig")
    (should (equal (buffer-string) "Vorher richtig"))
    (talktype-append " weiter")
    (talktype-end)
    (should (equal (buffer-string) "Vorher richtig weiter"))))

(ert-deftest talktype-test-text-typed-before-the-region-stays-outside ()
  (talktype-test--in-buffer "a"
    (talktype-begin)
    (talktype-append "diktiert")
    (save-excursion (goto-char 2) (insert "getippt "))
    (talktype-replace-region "neu")
    (talktype-end)
    (should (equal (buffer-string) "agetippt neu"))))

(ert-deftest talktype-test-refuses-read-only-buffers ()
  (talktype-test--in-buffer "nur lesen"
    (setq buffer-read-only t)
    (should-error (talktype-begin) :type 'user-error)
    (should-not talktype--overlay)))

;; Through `emacsclient --eval' the `user-error' reaches emacsclient only;
;; the reason has to be in the echo area and *Messages* too.
(ert-deftest talktype-test-a-refusal-messages-the-reason-and-signals ()
  (talktype-test--in-buffer "nur lesen"
    (setq buffer-read-only t)
    (let ((name (buffer-name))
          (start (with-current-buffer (messages-buffer) (point-max))))
      (should (equal (cadr (should-error (talktype-begin) :type 'user-error))
                     (format "TalkType: %s is read-only" name)))
      (should (string-match-p
               (regexp-quote (format "TalkType: %s is read-only\n" name))
               (with-current-buffer (messages-buffer)
                 (buffer-substring-no-properties start (point-max))))))))

(ert-deftest talktype-test-a-refusal-keeps-percent-signs-literal ()
  (should (equal (cadr (should-error (talktype--refuse "%s is read-only" "50%")
                                     :type 'user-error))
                 "TalkType: 50% is read-only")))

(ert-deftest talktype-test-refuses-the-minibuffer ()
  (let ((minibuffer (window-buffer (minibuffer-window))))
    (with-current-buffer minibuffer
      (should-error (talktype--check-writable minibuffer) :type 'user-error))))

(ert-deftest talktype-test-stops-when-the-buffer-turns-read-only ()
  (talktype-test--in-buffer "Text"
    (talktype-begin)
    (talktype-append " eins")
    (setq buffer-read-only t)
    (should-error (talktype-append " zwei") :type 'user-error)
    (should (equal (buffer-string) "Text eins"))))

(ert-deftest talktype-test-keeps-writing-into-the-original-buffer ()
  (let ((other (generate-new-buffer "*talktype-other*")))
    (unwind-protect
        (talktype-test--in-buffer "Original"
          (talktype-begin)
          (talktype-append " eins")
          (set-window-buffer (selected-window) other)
          (talktype-append " zwei")
          (talktype-end)
          (should (equal (buffer-string) "Original eins zwei"))
          (should (equal (with-current-buffer other (buffer-string)) "")))
      (kill-buffer other))))

(ert-deftest talktype-test-stops-when-the-buffer-is-killed ()
  (let ((buffer (generate-new-buffer "*talktype-gone*")))
    (set-window-buffer (selected-window) buffer)
    (talktype-begin)
    (kill-buffer buffer)
    (should-error (talktype-append " eins") :type 'user-error)
    (talktype-end)
    (should-not talktype--overlay)))

(ert-deftest talktype-test-begin-closes-a-dictation-left-open ()
  (talktype-test--in-buffer "x"
    (talktype-begin)
    (talktype-append " alt")
    (talktype-begin)
    (talktype-append " neu")
    (talktype-end)
    (should (equal (buffer-string) "x alt neu"))
    (should-not (get-char-property 3 'face))))

;; The commands used through M-x.

(ert-deftest talktype-test-all-four-are-commands ()
  (dolist (f '(talktype-begin talktype-append talktype-set-tail
               talktype-replace-region talktype-end))
    (should (commandp f))))

(ert-deftest talktype-test-commands-work-interactively ()
  (talktype-test--in-buffer "Hallo"
    (call-interactively #'talktype-begin)
    (should (overlayp talktype--overlay))
    (should (eq (overlay-buffer talktype--overlay) buffer))
    (cl-letf (((symbol-function 'read-string) (lambda (&rest _) " Welt")))
      (call-interactively #'talktype-append))
    (should (equal (buffer-string) "Hallo Welt"))
    (cl-letf (((symbol-function 'read-string) (lambda (&rest _) " du")))
      (call-interactively #'talktype-replace-region))
    (should (equal (buffer-string) "Hallo du"))
    (call-interactively #'talktype-end)
    (should-not talktype--overlay)
    (should (equal (buffer-string) "Hallo du"))))

(ert-deftest talktype-test-interactive-begin-refuses-messages ()
  (let ((previous (window-buffer (selected-window))))
    (unwind-protect
        (progn
          (set-window-buffer (selected-window) (messages-buffer))
          (should-error (call-interactively #'talktype-begin)
                        :type 'user-error)
          (should-not talktype--overlay))
      (set-window-buffer (selected-window) previous))))

(ert-deftest talktype-test-append-without-begin-is-refused ()
  (should-error (talktype-append "x") :type 'user-error))

;; `talktype-undo-last'.

(ert-deftest talktype-test-undo-last-removes-only-the-dictation ()
  (talktype-test--in-buffer "Hallo"
    (talktype-begin)
    (talktype-append " Welt")
    (talktype-end)
    ;; Typing elsewhere afterwards stays.
    (insert " von mir")
    (goto-char 7)
    (talktype-undo-last)
    (should (equal (buffer-string) "Hallo von mir"))
    ;; Point was inside the dictation: it lands where the text was.
    (should (= (point) 6))
    ;; Removed and forgotten.
    (should-error (talktype-undo-last) :type 'user-error)
    (should (equal (buffer-string) "Hallo von mir"))))

(ert-deftest talktype-test-undo-last-with-the-dictated-text-removes-it ()
  (talktype-test--in-buffer "Hallo"
    (talktype-begin)
    (talktype-append " Grüße")
    (talktype-append " aus Köln")
    (talktype-end)
    (talktype-undo-last " Grüße aus Köln")
    (should (equal (buffer-string) "Hallo"))))

(ert-deftest talktype-test-undo-last-with-other-text-refuses ()
  (talktype-test--in-buffer "Hallo"
    (talktype-begin)
    (talktype-append " Welt")
    (talktype-end)
    (should-error (talktype-undo-last " Welten") :type 'user-error)
    (should (equal (buffer-string) "Hallo Welt"))
    (should (string-match-p "another one"
                            (with-current-buffer (messages-buffer)
                              (buffer-string))))
    ;; Refused, not forgotten: without TEXT it still goes.
    (talktype-undo-last)
    (should (equal (buffer-string) "Hallo"))))

(ert-deftest talktype-test-undo-last-is-one-undo-step ()
  (talktype-test--in-buffer "Hallo"
    (talktype-begin)
    (dolist (words '(" eins" " zwei"))
      (talktype-append words)
      (undo-boundary))
    (talktype-end)
    (undo-boundary)
    (talktype-undo-last)
    (should (equal (buffer-string) "Hallo"))
    (talktype-test--undo-once)
    (should (equal (buffer-string) "Hallo eins zwei"))))

(ert-deftest talktype-test-undo-last-works-from-another-buffer ()
  (let ((other (generate-new-buffer "*talktype-other*")))
    (unwind-protect
        (talktype-test--in-buffer "Hallo"
          (talktype-begin)
          (talktype-append " Welt")
          (talktype-end)
          (set-window-buffer (selected-window) other)
          (with-current-buffer other
            (insert "untouched")
            (talktype-undo-last))
          (should (equal (buffer-string) "Hallo"))
          (should (equal (with-current-buffer other (buffer-string))
                         "untouched")))
      (kill-buffer other))))

(ert-deftest talktype-test-undo-last-refuses-an-edited-dictation ()
  (talktype-test--in-buffer "Hallo"
    (talktype-begin)
    (talktype-append " Welt")
    (talktype-end)
    (goto-char 9)
    (insert "X")
    (should-error (talktype-undo-last) :type 'user-error)
    (should (equal (buffer-string) "Hallo WeXlt"))))

(ert-deftest talktype-test-undo-last-refuses-a-read-only-buffer ()
  (talktype-test--in-buffer "Hallo"
    (talktype-begin)
    (talktype-append " Welt")
    (talktype-end)
    (setq buffer-read-only t)
    (should-error (talktype-undo-last) :type 'user-error)
    (should (equal (buffer-string) "Hallo Welt"))))

(ert-deftest talktype-test-undo-last-refuses-a-killed-buffer ()
  (talktype-test--in-buffer "x"
    (talktype-begin)
    (talktype-append " Welt")
    (talktype-end)
    (kill-buffer buffer)
    (should-error (talktype-undo-last) :type 'user-error)))

(ert-deftest talktype-test-undo-last-refuses-nothing-remembered ()
  (talktype-test--in-buffer "x"
    (setq talktype--last nil)
    (should-error (talktype-undo-last) :type 'user-error)))

(ert-deftest talktype-test-undo-last-refuses-while-dictating ()
  (talktype-test--in-buffer "x"
    (talktype-begin)
    (talktype-append " noch offen")
    (should-error (talktype-undo-last) :type 'user-error)
    (should (equal (buffer-string) "x noch offen"))))

(ert-deftest talktype-test-undo-last-is-a-command ()
  (should (commandp 'talktype-undo-last)))

;; The REC indicator.

(ert-deftest talktype-test-mode-line-while-a-dictation-is-open ()
  (talktype-test--in-buffer "x"
    (should-not (member talktype--mode-line-indicator global-mode-string))
    (talktype-begin)
    (should (member talktype--mode-line-indicator global-mode-string))
    (talktype-append " eins")
    (should (member talktype--mode-line-indicator global-mode-string))
    (talktype-end)
    (should-not (member talktype--mode-line-indicator global-mode-string))))

(ert-deftest talktype-test-mode-line-gone-after-a-failed-begin ()
  (let ((ro (generate-new-buffer "*talktype-ro*")))
    (unwind-protect
        (talktype-test--in-buffer "x"
          (talktype-begin)
          (talktype-append " alt")
          (should (member talktype--mode-line-indicator global-mode-string))
          ;; The next begin closes the left-over dictation first, then
          ;; refuses in the read-only buffer: nothing stays open.
          (with-current-buffer ro (setq buffer-read-only t))
          (set-window-buffer (selected-window) ro)
          (should-error (talktype-begin) :type 'user-error)
          (should-not talktype--overlay)
          (should-not (member talktype--mode-line-indicator
                              global-mode-string)))
      (kill-buffer ro))))

(ert-deftest talktype-test-mode-line-stays-off-when-turned-off ()
  (let ((talktype-mode-line nil))
    (talktype-test--in-buffer "x"
      (talktype-begin)
      (talktype-append " eins")
      (should-not (member talktype--mode-line-indicator global-mode-string))
      (talktype-end))))

(ert-deftest talktype-test-mode-line-indicator-says-rec ()
  (should (equal talktype--mode-line-indicator " ● REC"))
  (should (eq (get-text-property 0 'face talktype--mode-line-indicator)
              'talktype-recording)))

;; Edits that are not TalkType's.

(ert-deftest talktype-test-undo-last-refuses-an-edit-during-dictation ()
  (talktype-test--in-buffer "x"
    (talktype-begin)
    (talktype-append "hello")
    ;; An edit inside the open region is not TalkType's, so undoing the
    ;; dictation must not take it along.
    (goto-char 4)
    (insert "X")
    (talktype-end)
    (should-error (talktype-undo-last) :type 'user-error)
    (should (equal (buffer-string) "xheXllo"))))

(ert-deftest talktype-test-undo-last-refuses-a-change-hook-edit ()
  (talktype-test--in-buffer "x"
    ;; A change hook's edit inside the region is not TalkType's either.
    (let ((done nil))
      (add-hook 'after-change-functions
                (lambda (_beg _end _len)
                  (unless done
                    (setq done t)
                    (save-excursion (goto-char 4) (insert "X"))))
                nil t)
      (talktype-begin)
      (talktype-append "hello")
      (talktype-end)
      (should-error (talktype-undo-last) :type 'user-error)
      (should (equal (buffer-string) "xheXllo")))))

(ert-deftest talktype-test-undo-last-refuses-an-overwritten-edit ()
  (talktype-test--in-buffer "x"
    ;; An edit that a later TalkType write overwrites still poisons the
    ;; dictation: something else touched it while it was open.
    (talktype-begin)
    (talktype-append "hello")
    (goto-char 4)
    (insert "X")
    (talktype-replace-region "hello")
    (talktype-end)
    (should-error (talktype-undo-last) :type 'user-error)
    (should (equal (buffer-string) "xhello"))))

(ert-deftest talktype-test-undo-last-ignores-edits-outside-the-dictation ()
  (talktype-test--in-buffer "Hallo"
    (talktype-begin)
    (talktype-append " Welt")
    ;; An edit next to the open region stays outside it.
    (goto-char (point-min))
    (insert "!")
    (talktype-end)
    (talktype-undo-last)
    (should (equal (buffer-string) "!Hallo"))))

;; Narrowing.

(ert-deftest talktype-test-end-closes-a-dictation-while-narrowed ()
  (talktype-test--in-buffer "Hallo\nWelt\n"
    (talktype-begin)
    (talktype-append " eins")
    ;; The dictation is outside the restriction: end still closes it.
    (narrow-to-region 1 7)
    (talktype-end)
    (should-not talktype--overlay)
    (should-not (member talktype--mode-line-indicator global-mode-string))
    (widen)
    (should (equal (buffer-string) "Hallo\nWelt\n eins"))
    (should-not (get-char-property 13 'face))
    (should talktype--last)
    (talktype-undo-last)
    (should (equal (buffer-string) "Hallo\nWelt\n"))))

(ert-deftest talktype-test-undo-last-works-while-narrowed ()
  (talktype-test--in-buffer "Hallo\nWelt\n"
    (talktype-begin)
    (talktype-append " eins")
    (talktype-end)
    (narrow-to-region 1 7)
    (talktype-undo-last)
    (widen)
    (should (equal (buffer-string) "Hallo\nWelt\n"))))

;; `global-mode-string' is global state, not the current buffer's.

(ert-deftest talktype-test-mode-line-hits-the-default-value ()
  (talktype-test--in-buffer "x"
    ;; A buffer-local value must not swallow the indicator.
    (setq-local global-mode-string '("local"))
    (talktype-begin)
    (should (member talktype--mode-line-indicator
                    (default-value 'global-mode-string)))
    (should-not (member talktype--mode-line-indicator global-mode-string))
    (talktype-end)
    (should-not (member talktype--mode-line-indicator
                        (default-value 'global-mode-string)))
    (should (equal global-mode-string '("local")))))

;; A list whose first element is a symbol is a conditional in a mode
;; line: (SYMBOL THEN ELSE) shows one branch and drops the rest.  EMMS's
;; `emms-mode-line-string' first made the lighter vanish that way.
;; Batch Emacs renders no mode line (`format-mode-line' gives ""), so
;; the tests pin the exact value.

(defvar talktype-test--emms-string nil
  "Stands for `emms-mode-line-string', nil while nothing plays.")

(defmacro talktype-test--with-global (value &rest body)
  "Run BODY with the default `global-mode-string' set to VALUE."
  (declare (indent 1))
  `(let ((saved (default-value 'global-mode-string)))
     (unwind-protect
         (progn (set-default 'global-mode-string (copy-tree ,value)) ,@body)
       (set-default 'global-mode-string saved))))

(ert-deftest talktype-test-global-add-wraps-a-leading-symbol ()
  (talktype-test--with-global '(talktype-test--emms-string " A " " B " " C ")
    (talktype--global-add talktype--status-element)
    (should (equal (default-value 'global-mode-string)
                   `("" (talktype-test--emms-string " A " " B " " C ")
                     ,talktype--status-element)))))

(ert-deftest talktype-test-global-guard-keeps-a-conditional ()
  ;; Someone's deliberate (FLAG THEN ELSE) still shows one branch.
  (talktype-test--with-global '(talktype-test--emms-string " ON " " OFF ")
    (talktype--global-add talktype--status-element)
    (should (equal (default-value 'global-mode-string)
                   `("" (talktype-test--emms-string " ON " " OFF ")
                     ,talktype--status-element)))))

(ert-deftest talktype-test-global-guard-wraps-a-keyword-construct ()
  (talktype-test--with-global '(:eval (ignore))
    (talktype--global-add talktype--status-element)
    (should (equal (default-value 'global-mode-string)
                   `("" (:eval (ignore)) ,talktype--status-element)))))

(ert-deftest talktype-test-global-add-wraps-an-atom-symbol ()
  (talktype-test--with-global 'talktype-test--emms-string
    (talktype--global-add talktype--status-element)
    (should (equal (default-value 'global-mode-string)
                   `("" (talktype-test--emms-string)
                     ,talktype--status-element)))))

(ert-deftest talktype-test-rec-indicator-wraps-a-leading-symbol ()
  (let ((talktype-mode-line t))
    (talktype-test--with-global '(talktype-test--emms-string " A " " B " " C ")
      (talktype--mode-line-show)
      (should (equal (default-value 'global-mode-string)
                     `("" (talktype-test--emms-string " A " " B " " C ")
                       ,talktype--mode-line-indicator)))
      (talktype--mode-line-hide)
      (should (equal (default-value 'global-mode-string)
                     '("" (talktype-test--emms-string " A " " B " " C ")))))))

(ert-deftest talktype-test-status-refresh-repairs-a-leading-symbol ()
  ;; A symbol put in front after `talktype-mode' started.
  (talktype-test--with-global `(talktype-test--emms-string " A " " B "
                                ,talktype--status-element)
    (cl-letf (((symbol-function 'talktype--status-run) #'ignore)
              (talktype-mode t))
      (talktype--status-refresh)
      (should (equal (default-value 'global-mode-string)
                     `("" (talktype-test--emms-string " A " " B ")
                       ,talktype--status-element))))))

(ert-deftest talktype-test-global-guard-leaves-other-lists-alone ()
  (dolist (value '(nil ("" a) ((:eval (x)) "b") " s"))
    (talktype-test--with-global value
      (talktype--global-guard)
      (talktype--global-guard)
      (should (equal (default-value 'global-mode-string) value)))))

(ert-deftest talktype-test-global-guard-is-idempotent ()
  (talktype-test--with-global '(talktype-test--emms-string " A ")
    (talktype--global-guard)
    (talktype--global-guard)
    (should (equal (default-value 'global-mode-string)
                   '("" (talktype-test--emms-string " A "))))))

;; The tail: unsettled words at the end of the open dictation.

(defun talktype-test--tail ()
  "The text of the open dictation's tail, or nil without one."
  (and (overlayp talktype--tail)
       (buffer-substring-no-properties (overlay-start talktype--tail)
                                       (overlay-end talktype--tail))))

(ert-deftest talktype-test-set-tail-shows-replaces-and-clears ()
  (talktype-test--in-buffer "Hallo"
    (talktype-begin)
    (talktype-set-tail " Welt")
    (should (equal (buffer-string) "Hallo Welt"))
    (should (equal (talktype-test--tail) " Welt"))
    (should (eq (get-char-property 7 'face) 'talktype-tentative))
    (talktype-set-tail " Welt, wie")
    (should (equal (buffer-string) "Hallo Welt, wie"))
    (should (equal (talktype-test--tail) " Welt, wie"))
    (talktype-set-tail "")
    (should (equal (buffer-string) "Hallo"))
    (should-not talktype--tail)
    (should (overlayp talktype--overlay))))

(ert-deftest talktype-test-append-goes-before-the-tail ()
  (talktype-test--in-buffer "Hallo"
    (talktype-begin)
    (talktype-set-tail " Welt wie")
    (talktype-append " Welt")
    (should (equal (buffer-string) "Hallo Welt Welt wie"))
    (should (eq (get-char-property 7 'face) 'talktype-provisional))
    (should (equal (talktype-test--tail) " Welt wie"))
    (talktype-set-tail " wie geht's")
    (should (equal (buffer-string) "Hallo Welt wie geht's"))
    (should (equal (buffer-substring-no-properties
                    (overlay-start talktype--overlay)
                    (overlay-end talktype--overlay))
                   " Welt wie geht's"))))

(ert-deftest talktype-test-replace-region-keeps-the-tail ()
  (talktype-test--in-buffer "x"
    (talktype-begin)
    (talktype-append " falsch")
    (talktype-set-tail " und mehr")
    (talktype-replace-region " richtig")
    (should (equal (buffer-string) "x richtig und mehr"))
    (should (equal (talktype-test--tail) " und mehr"))))

(ert-deftest talktype-test-end-drops-the-tail-and-keeps-settled-text ()
  (talktype-test--in-buffer "Hallo"
    (talktype-begin)
    (talktype-append " Welt")
    (talktype-set-tail " wie geht")
    (talktype-end)
    (should (equal (buffer-string) "Hallo Welt"))
    (should-not talktype--tail)
    (should-not (get-char-property 7 'face))
    (should (equal (nth 3 talktype--last) " Welt"))
    (should-not (nth 4 talktype--last))))

(ert-deftest talktype-test-a-tail-is-not-part-of-the-undo-step ()
  (talktype-test--in-buffer "Hallo"
    (talktype-begin)
    (talktype-set-tail " eins")
    (undo-boundary)
    (talktype-append " eins")
    (undo-boundary)
    (talktype-set-tail " zwei")
    (undo-boundary)
    (talktype-end)
    (should (equal (buffer-string) "Hallo eins"))
    (talktype-test--undo-once)
    (should (equal (buffer-string) "Hallo"))))

(ert-deftest talktype-test-undo-last-removes-only-settled-text-after-a-tail ()
  (talktype-test--in-buffer "Hallo"
    (talktype-begin)
    (talktype-append " Welt")
    (talktype-set-tail " und so")
    (talktype-end)
    (talktype-undo-last " Welt")
    (should (equal (buffer-string) "Hallo"))))

(ert-deftest talktype-test-point-follows-the-tail-from-the-end ()
  (talktype-test--in-buffer "Hallo"
    (talktype-begin)
    (talktype-set-tail " Welt")
    (should (= (point) (point-max)))
    (talktype-append " Welt")
    (should (= (point) (point-max)))
    (talktype-set-tail " wie")
    (should (= (point) (point-max)))
    (talktype-end)
    (should (= (point) (point-max)))
    (should (equal (buffer-string) "Hallo Welt"))))

(ert-deftest talktype-test-text-typed-after-the-tail-stays ()
  (talktype-test--in-buffer "Hallo"
    (talktype-begin)
    (talktype-append " Welt")
    (talktype-set-tail " wie")
    (goto-char (point-max))
    (insert "!")
    (talktype-set-tail " wie geht")
    (should (equal (buffer-string) "Hallo Welt wie geht!"))
    (talktype-end)
    (should (equal (buffer-string) "Hallo Welt!"))
    ;; Typed outside the dictation: undoing it leaves "!" alone.
    (talktype-undo-last " Welt")
    (should (equal (buffer-string) "Hallo!"))))

(ert-deftest talktype-test-an-edit-inside-the-tail-counts-as-an-edit ()
  (talktype-test--in-buffer "x"
    (talktype-begin)
    (talktype-append " eins")
    (talktype-set-tail " zwei")
    (goto-char 9)
    (insert "X")
    (talktype-set-tail " drei")
    (talktype-end)
    (should (equal (buffer-string) "x eins"))
    (should-error (talktype-undo-last) :type 'user-error)
    (should (equal (buffer-string) "x eins"))))

(ert-deftest talktype-test-set-tail-keeps-the-mark-active ()
  (talktype-test--in-buffer "markiert"
    (let ((transient-mark-mode t))
      (push-mark (point-min) t t)
      (setq deactivate-mark nil)
      (talktype-begin)
      (talktype-set-tail " vielleicht")
      (talktype-end)
      (should-not deactivate-mark)
      (should (region-active-p))
      (should (= (mark) (point-min))))))

(ert-deftest talktype-test-set-tail-without-begin-is-refused ()
  (should-error (talktype-set-tail "x") :type 'user-error))

(ert-deftest talktype-test-set-tail-refuses-a-read-only-buffer ()
  (talktype-test--in-buffer "Text"
    (talktype-begin)
    (talktype-set-tail " eins")
    (setq buffer-read-only t)
    (should-error (talktype-set-tail " zwei") :type 'user-error)
    (should (equal (buffer-string) "Text eins"))))

(ert-deftest talktype-test-end-drops-the-tail-of-a-read-only-buffer ()
  (talktype-test--in-buffer "Text"
    (talktype-begin)
    (talktype-append " eins")
    (talktype-set-tail " zwei")
    (setq buffer-read-only t)
    (talktype-end)
    (should (equal (buffer-string) "Text eins"))
    (should-not talktype--overlay)))

(ert-deftest talktype-test-end-drops-the-tail-while-narrowed ()
  (talktype-test--in-buffer "Hallo\nWelt\n"
    (talktype-begin)
    (talktype-append " eins")
    (talktype-set-tail " zwei")
    (narrow-to-region 1 7)
    (talktype-end)
    (widen)
    (should (equal (buffer-string) "Hallo\nWelt\n eins"))
    (talktype-undo-last)
    (should (equal (buffer-string) "Hallo\nWelt\n"))))

(ert-deftest talktype-test-end-with-a-killed-buffer-and-a-tail ()
  (let ((buffer (generate-new-buffer "*talktype-gone*")))
    (set-window-buffer (selected-window) buffer)
    (talktype-begin)
    (talktype-set-tail " eins")
    (kill-buffer buffer)
    (talktype-end)
    (should-not talktype--overlay)
    (should-not talktype--tail)))

(ert-deftest talktype-test-begin-drops-the-tail-of-a-dictation-left-open ()
  (talktype-test--in-buffer "x"
    (talktype-begin)
    (talktype-append " alt")
    (talktype-set-tail " weg")
    (talktype-begin)
    (should-not talktype--tail)
    (talktype-append " neu")
    (talktype-end)
    (should (equal (buffer-string) "x alt neu"))))

;;; Profiles (#125)

(defmacro talktype-test--listing (json &rest body)
  "Run BODY with `call-process' printing JSON as `talktype-profile' would.
The calls' arguments are collected in `calls'."
  (declare (indent 1))
  `(let ((calls nil))
     (cl-letf (((symbol-function 'call-process)
                (lambda (program _infile _destination _display &rest args)
                  (push (cons program args) calls)
                  (insert ,json)
                  0)))
       ,@body)))

(ert-deftest talktype-test-profiles-reads-the-json-listing ()
  (talktype-test--listing
      "{\"active\": \"api\", \"state\": \"link\", \"profiles\": [\"api\", \"local\"]}\n"
    (let ((talktype-profile-command "my-profile"))
      (let ((data (talktype--profiles)))
        (should (equal (alist-get 'active data) "api"))
        (should (equal (alist-get 'profiles data) '("api" "local"))))
      (should (equal calls '(("my-profile" "--json")))))))

(ert-deftest talktype-test-profiles-reads-null-as-no-active-profile ()
  (talktype-test--listing
      "{\"active\": null, \"state\": \"none\", \"profiles\": []}"
    (should (null (alist-get 'active (talktype--profiles))))))

(ert-deftest talktype-test-profiles-refuses-a-failing-command ()
  (cl-letf (((symbol-function 'call-process) (lambda (&rest _) 1)))
    (should-error (talktype--profiles) :type 'user-error))
  ;; The command's stderr is part of the error.
  (cl-letf (((symbol-function 'call-process)
             (lambda (_program _infile destination &rest _)
               (with-temp-file (cadr destination) (insert "broken\n"))
               1)))
    (should (equal (cadr (should-error (talktype--profiles)
                                       :type 'user-error))
                   "TalkType: talktype-profile --json failed (1): broken")))
  (let ((talktype-profile-command "talktype-profile-does-not-exist"))
    (should-error (talktype--profiles) :type 'user-error))
  (talktype-test--listing "Traceback"
    (should-error (talktype--profiles) :type 'user-error)))

(ert-deftest talktype-test-read-profile-offers-profiles-and-none ()
  (talktype-test--listing
      "{\"active\": \"local\", \"state\": \"link\", \"profiles\": [\"api\", \"local\"]}"
    (let (seen)
      (let ((completing-read-function
             (lambda (prompt collection _pred require-match _initial _hist def
                             &rest _)
               (let ((annotate (plist-get completion-extra-properties
                                          :annotation-function)))
                 (setq seen (list prompt collection require-match def
                                  (funcall annotate "local")
                                  (funcall annotate "api"))))
               "api")))
        (should (equal (talktype--read-profile) "api")))
      (should (equal seen '("TalkType profile (active: local): "
                            ("api" "local" "none") t "local"
                            "  (active)" nil))))))

(ert-deftest talktype-test-read-profile-marks-none-without-a-profile ()
  (talktype-test--listing
      "{\"active\": null, \"state\": \"none\", \"profiles\": [\"api\"]}"
    (let (seen)
      (let ((completing-read-function
             (lambda (prompt _collection _pred _require-match _initial _hist def
                             &rest _)
               (setq seen (list prompt def))
               "none")))
        (talktype--read-profile))
      (should (equal seen '("TalkType profile (active: none): " "none"))))))

;; Profiles in folders below profiles/ (#129)

(ert-deftest talktype-test-read-profile-offers-grouped-profiles ()
  (talktype-test--listing
      "{\"active\": \"api/openai\", \"state\": \"link\",
        \"profiles\": [\"local\", \"api/mistral\", \"api/openai\", \"a/b/deep\"],
        \"groups\": {\"\": [\"local\"], \"api\": [\"api/mistral\", \"api/openai\"],
                     \"a/b\": [\"a/b/deep\"]}}"
    (let (seen)
      (let ((completing-read-function
             (lambda (prompt collection _pred _require-match _initial _hist def
                             &rest _)
               (let ((annotate (plist-get completion-extra-properties
                                          :annotation-function))
                     (group (plist-get completion-extra-properties
                                       :group-function)))
                 (setq seen
                       (list prompt collection def
                             (funcall annotate "api/openai")
                             (funcall annotate "api/mistral")
                             (mapcar (lambda (name) (funcall group name nil))
                                     collection)
                             (funcall group "api/openai" t))))
               "api/mistral")))
        (should (equal (talktype--read-profile) "api/mistral")))
      (should (equal seen
                     '("TalkType profile (active: api/openai): "
                       ("local" "api/mistral" "api/openai" "a/b/deep" "none")
                       "api/openai" "  (active)" nil
                       ("profiles" "api" "api" "a/b" "profiles")
                       "api/openai"))))))

(ert-deftest talktype-test-profile-group-names-the-folder ()
  (should (equal (talktype--profile-group "local" nil) "profiles"))
  (should (equal (talktype--profile-group "none" nil) "profiles"))
  (should (equal (talktype--profile-group "api/openai" nil) "api"))
  (should (equal (talktype--profile-group "a/b/deep" nil) "a/b"))
  ;; The candidate itself is the whole name, what `use' takes.
  (should (equal (talktype--profile-group "a/b/deep" t) "a/b/deep")))

(ert-deftest talktype-test-switch-profile-passes-a-grouped-name-whole ()
  (let ((talktype-profile-command "my-profile")
        args)
    (cl-letf (((symbol-function 'make-process)
               (lambda (&rest plist) (setq args plist) nil))
              ((symbol-function 'message) #'ignore))
      (talktype-switch-profile "api/openai"))
    (should (equal (plist-get args :command)
                   '("my-profile" "use" "api/openai")))
    (kill-buffer (plist-get args :buffer))))

(ert-deftest talktype-test-switch-profile-groups-in-real-completion ()
  ;; Emacs's own completion groups the candidates by folder (Emacs 30+).
  (skip-unless (>= emacs-major-version 30))
  (talktype-test--listing
      "{\"active\": \"local\", \"state\": \"link\",
        \"profiles\": [\"local\", \"api/openai\"], \"groups\": {}}"
    (let (groups)
      (let ((completing-read-function
             (lambda (_prompt collection &rest _)
               (let ((metadata (completion-metadata "" collection nil)))
                 (setq groups
                       (mapcar (lambda (name)
                                 (funcall (completion-metadata-get
                                           metadata 'group-function)
                                          name nil))
                               '("local" "api/openai"))))
               "local")))
        (talktype--read-profile))
      (should (equal groups '("profiles" "api"))))))

(ert-deftest talktype-test-switch-profile-runs-the-command-in-the-background ()
  (let ((talktype-profile-command "my-profile")
        args)
    (cl-letf (((symbol-function 'make-process)
               (lambda (&rest plist) (setq args plist) nil))
              ((symbol-function 'message) #'ignore))
      (talktype-switch-profile "api"))
    (should (equal (plist-get args :command) '("my-profile" "use" "api")))
    (should (eq (plist-get args :sentinel) #'talktype--profile-sentinel))
    (should (plist-get args :noquery))
    (kill-buffer (plist-get args :buffer))))

(ert-deftest talktype-test-switch-profile-refuses-an-empty-name ()
  (cl-letf (((symbol-function 'make-process)
             (lambda (&rest _) (error "Must not run"))))
    (should-error (talktype-switch-profile "") :type 'user-error)))

(ert-deftest talktype-test-switch-profile-reports-a-missing-command ()
  (let ((talktype-profile-command "talktype-profile-does-not-exist")
        (before (length (buffer-list))))
    (should-error (talktype-switch-profile "api") :type 'user-error)
    (should (= (length (buffer-list)) before))))

(defun talktype-test--switch-with-script (script)
  "Run `talktype-switch-profile' \"api\" with SCRIPT as the command.
Return the messages it showed, once the process has ended."
  (let* ((file (make-temp-file "talktype-profile-" nil ".sh" script))
         (talktype-profile-command file)
         (messages nil))
    (unwind-protect
        (progn
          (set-file-modes file #o700)
          (cl-letf (((symbol-function 'message)
                     (lambda (format-string &rest args)
                       (push (apply #'format format-string args) messages))))
            (let ((process (talktype-test--switch-process "api")))
              (while (process-live-p process)
                (accept-process-output process 0.1))
              ;; The sentinel runs once more output is accepted.
              (accept-process-output nil 0.1)
              (should-not (buffer-live-p (process-buffer process)))))
          (nreverse messages))
      (delete-file file))))

(defun talktype-test--switch-process (name)
  "Call `talktype-switch-profile' with NAME; return the process it started."
  (let (process)
    (cl-letf* ((make (symbol-function 'make-process))
               ((symbol-function 'make-process)
                (lambda (&rest args) (setq process (apply make args)))))
      (talktype-switch-profile name))
    process))

(ert-deftest talktype-test-switch-profile-shows-the-commands-output ()
  (should (equal (talktype-test--switch-with-script
                  "#!/bin/sh\necho \"Profile: $2. TalkType restarted.\"\n")
                 '("TalkType: switching to profile api..."
                   "TalkType: Profile: api. TalkType restarted."))))

(ert-deftest talktype-test-switch-profile-shows-an-error-or-the-exit-code ()
  (should (equal (cadr (talktype-test--switch-with-script
                        "#!/bin/sh\necho \"talktype-profile: no profile 'api'\" >&2\nexit 1\n"))
                 "TalkType: talktype-profile: no profile 'api'"))
  (should (string-match-p
           "exited with 3\\'"
           (cadr (talktype-test--switch-with-script "#!/bin/sh\nexit 3\n")))))

;; json-null is nil unless someone set it.
(ert-deftest talktype-test-profiles-reads-null-as-nil-whatever-json-null-is ()
  (let ((json-null :null))
    (talktype-test--listing
        "{\"active\": null, \"state\": \"none\", \"profiles\": []}"
      (should (null (alist-get 'active (talktype--profiles)))))))

(ert-deftest talktype-test-read-profile-refuses-a-profile-yaml-file ()
  (talktype-test--listing
      "{\"active\": null, \"state\": \"file\", \"profiles\": [\"api\"]}"
    (let ((completing-read-function
           (lambda (&rest _) (error "Must not ask"))))
      (should-error (talktype--read-profile) :type 'user-error))))

(ert-deftest talktype-test-read-profile-does-not-mark-a-missing-profile ()
  (talktype-test--listing
      "{\"active\": \"gone\", \"state\": \"missing\", \"profiles\": [\"api\"]}"
    (let (seen)
      (let ((completing-read-function
             (lambda (prompt _collection _pred _require-match _initial _hist def
                             &rest _)
               (setq seen (list prompt def
                                (funcall (plist-get completion-extra-properties
                                                    :annotation-function)
                                         "none")))
               "api")))
        (talktype--read-profile))
      (should (equal seen '("TalkType profile (active: none, gone is missing): "
                            "none" "  (active)"))))))

;; Usage (#138)

(defun talktype-test--usage-with-script (script &optional no-balance)
  "Run `talktype-usage' with SCRIPT as the command, NO-BALANCE as prefix.
Return the messages it showed, once the process has ended."
  (let* ((file (make-temp-file "talktype-usage-" nil ".sh" script))
         (talktype-usage-command file)
         (messages nil)
         process)
    (unwind-protect
        (progn
          (set-file-modes file #o700)
          (when (get-buffer "*TalkType usage*")
            (kill-buffer "*TalkType usage*"))
          (cl-letf* ((make (symbol-function 'make-process))
                     ((symbol-function 'make-process)
                      (lambda (&rest args) (setq process (apply make args))))
                     ((symbol-function 'display-buffer) #'ignore)
                     ((symbol-function 'message)
                      (lambda (format-string &rest args)
                        (push (apply #'format format-string args) messages))))
            (talktype-usage no-balance)
            (while (process-live-p process)
              (accept-process-output process 0.1))
            (accept-process-output nil 0.1)
            (should-not (buffer-live-p (process-buffer process))))
          (nreverse messages))
      (delete-file file))))

(ert-deftest talktype-test-usage-runs-the-command-in-the-background ()
  (let ((talktype-usage-command "my-usage")
        args)
    (cl-letf (((symbol-function 'make-process)
               (lambda (&rest plist) (setq args plist) nil))
              ((symbol-function 'message) #'ignore))
      (talktype-usage))
    (should (equal (plist-get args :command) '("my-usage")))
    (should (eq (plist-get args :sentinel) #'talktype--usage-sentinel))
    (should (plist-get args :noquery))
    (kill-buffer (plist-get args :buffer))))

(ert-deftest talktype-test-usage-with-a-prefix-asks-no-provider ()
  (let ((talktype-usage-command "my-usage")
        args)
    (cl-letf (((symbol-function 'make-process)
               (lambda (&rest plist) (setq args plist) nil))
              ((symbol-function 'message) #'ignore))
      (talktype-usage '(4)))
    (should (equal (plist-get args :command) '("my-usage" "--no-balance")))
    (kill-buffer (plist-get args :buffer))))

(ert-deftest talktype-test-usage-shows-the-summary-in-its-buffer ()
  (should (equal (talktype-test--usage-with-script
                  "#!/bin/sh\necho \"TalkType usage, estimated $*\"\necho \"  deepgram 2.0 min\"\n")
                 '("TalkType: reading usage..." "TalkType: usage")))
  (with-current-buffer "*TalkType usage*"
    (should (equal (buffer-string)
                   "TalkType usage, estimated \n  deepgram 2.0 min\n"))
    (should (eq major-mode 'talktype-usage-mode))
    (should (derived-mode-p 'special-mode))
    (should buffer-read-only))
  (talktype-test--usage-with-script "#!/bin/sh\necho \"args: $*\"\n" t)
  (with-current-buffer "*TalkType usage*"
    (should (equal (buffer-string) "args: --no-balance\n")))
  (kill-buffer "*TalkType usage*"))

(ert-deftest talktype-test-usage-shows-the-summary-of-a-failed-balance-read ()
  (should (string-match-p
           "\\`TalkType: usage (.* exited with 1)\\'"
           (cadr (talktype-test--usage-with-script
                  "#!/bin/sh\necho summary\necho 'Balances not read: config'\nexit 1\n"))))
  (with-current-buffer "*TalkType usage*"
    (should (string-match-p "Balances not read" (buffer-string))))
  (kill-buffer "*TalkType usage*"))

(ert-deftest talktype-test-usage-without-output-says-how-it-ended ()
  (should (string-match-p
           "exited with 3\\'"
           (cadr (talktype-test--usage-with-script "#!/bin/sh\nexit 3\n"))))
  (should-not (get-buffer "*TalkType usage*")))

(ert-deftest talktype-test-usage-reports-a-missing-command ()
  (let ((talktype-usage-command "talktype-usage-does-not-exist")
        (before (length (buffer-list))))
    (should-error (talktype-usage) :type 'user-error)
    (should (= (length (buffer-list)) before))))

(defun talktype-test--usage-buffer (text no-balance)
  "Make the usage buffer with TEXT as `talktype-usage' left it."
  (with-current-buffer (get-buffer-create "*TalkType usage*")
    (let ((inhibit-read-only t))
      (erase-buffer)
      (insert text))
    (talktype-usage-mode)
    (setq talktype--usage-no-balance no-balance
          revert-buffer-function #'talktype--usage-revert)
    (current-buffer)))

(ert-deftest talktype-test-usage-g-runs-the-command-again ()
  (let ((talktype-usage-command "my-usage")
        (runs nil))
    (with-current-buffer (talktype-test--usage-buffer "old\n" t)
      (cl-letf (((symbol-function 'make-process)
                 (lambda (&rest plist) (push plist runs) nil))
                ((symbol-function 'message) #'ignore))
        (revert-buffer)
        (should (equal (plist-get (car runs) :command)
                       '("my-usage" "--no-balance")))
        (should talktype--usage-refreshing)
        (should (equal (buffer-string) "old\n"))
        ;; A second g while one runs starts nothing.
        (revert-buffer)
        (should (= (length runs) 1))
        (kill-buffer (plist-get (car runs) :buffer))))
    (kill-buffer "*TalkType usage*")))

(ert-deftest talktype-test-usage-mode-keys ()
  (should (eq (lookup-key talktype-usage-mode-map "g") 'revert-buffer))
  (should (eq (lookup-key talktype-usage-mode-map "q") 'quit-window))
  (with-temp-buffer
    (talktype-usage-mode)
    (should (derived-mode-p 'special-mode))
    (should (eq (key-binding "g") 'revert-buffer))))

(ert-deftest talktype-test-usage-evil-setup-binds-motion-state ()
  (let (initial bindings)
    (cl-letf (((symbol-function 'evil-set-initial-state)
               (lambda (&rest args) (push args initial)))
              ((symbol-function 'evil-define-key*)
               (lambda (&rest args) (push args bindings))))
      (talktype--usage-evil-setup))
    (should (equal initial '((talktype-usage-mode motion))))
    (should (member (list 'motion talktype-usage-mode-map
                          "gr" #'revert-buffer
                          "P" #'talktype-usage-toggle-by-profile
                          "q" #'quit-window)
                    bindings))))

(ert-deftest talktype-test-usage-p-toggles-the-sums-per-profile ()
  (should (eq (lookup-key talktype-usage-mode-map "P")
              'talktype-usage-toggle-by-profile))
  (let ((talktype-usage-command "my-usage")
        (runs nil))
    (with-current-buffer (talktype-test--usage-buffer "old\n" t)
      (cl-letf (((symbol-function 'make-process)
                 (lambda (&rest plist) (push plist runs) nil))
                ((symbol-function 'message) #'ignore))
        (talktype-usage-toggle-by-profile)
        (should (equal (plist-get (car runs) :command)
                       '("my-usage" "--no-balance" "--by-profile")))
        (kill-buffer (plist-get (car runs) :buffer))
        ;; g keeps the view the buffer shows, so a shown profile view stays.
        (setq talktype--usage-refreshing nil
              talktype--usage-by-profile t)
        (revert-buffer)
        (should (member "--by-profile" (plist-get (car runs) :command)))
        (kill-buffer (plist-get (car runs) :buffer))
        ;; P in the profile view goes back to providers.
        (setq talktype--usage-refreshing nil)
        (talktype-usage-toggle-by-profile)
        (should-not (member "--by-profile" (plist-get (car runs) :command)))
        (kill-buffer (plist-get (car runs) :buffer))))
    (kill-buffer "*TalkType usage*")))

(ert-deftest talktype-test-usage-the-view-is-kept-in-the-buffer ()
  (talktype-test--usage-with-script "#!/bin/sh\necho \"args: $*\"\n")
  (with-current-buffer "*TalkType usage*"
    (should-not talktype--usage-by-profile))
  (kill-buffer "*TalkType usage*"))

(ert-deftest talktype-test-usage-evil-is-not-touched-without-evil ()
  (should-not (featurep 'evil))
  (should-not (fboundp 'evil-set-initial-state))
  ;; Loading the file without evil runs no evil function.
  (load (expand-file-name "talktype.el"
                          (file-name-directory
                           (locate-library "talktype")))
        nil t)
  (should-not (fboundp 'evil-define-key*)))

(ert-deftest talktype-test-usage-evil-setup-runs-when-evil-loads ()
  ;; The file was loaded before, so its hook on `evil' is already in
  ;; `after-load-alist'; drop it (restored afterwards) to count only
  ;; this load's.
  (let (initial bindings (features features)
        (after-load-alist (copy-sequence after-load-alist)))
    (cl-letf (((symbol-function 'evil-set-initial-state)
               (lambda (&rest args) (push args initial)))
              ((symbol-function 'evil-define-key*)
               (lambda (&rest args) (push args bindings))))
      (setq after-load-alist (assq-delete-all 'evil after-load-alist))
      (load (expand-file-name "talktype.el"
                              (file-name-directory
                               (locate-library "talktype")))
            nil t)
      (should-not initial)
      (provide 'evil)
      (should (equal initial '((talktype-usage-mode motion))))
      (should bindings))))

(ert-deftest talktype-test-usage-g-without-prefix-asks-the-providers ()
  (let ((talktype-usage-command "my-usage") runs)
    (with-current-buffer (talktype-test--usage-buffer "old\n" nil)
      (cl-letf (((symbol-function 'make-process)
                 (lambda (&rest plist) (push plist runs) nil))
                ((symbol-function 'message) #'ignore))
        (revert-buffer)
        (should (equal (plist-get (car runs) :command) '("my-usage")))
        (kill-buffer (plist-get (car runs) :buffer))))
    (kill-buffer "*TalkType usage*")))

(ert-deftest talktype-test-usage-g-refreshes-and-keeps-the-line ()
  (talktype-test--usage-with-script "#!/bin/sh\nprintf 'a\\nb\\nc\\n'\n" t)
  (with-current-buffer "*TalkType usage*"
    (goto-char (point-min))
    (forward-line 1)
    (should (equal (line-number-at-pos) 2)))
  (let* ((file (make-temp-file "talktype-usage-" nil ".sh"
                               "#!/bin/sh\nprintf \"x $*\\ny\\n\"\n"))
         (talktype-usage-command file)
         process)
    (unwind-protect
        (with-current-buffer "*TalkType usage*"
          (set-file-modes file #o700)
          (cl-letf* ((make (symbol-function 'make-process))
                     ((symbol-function 'make-process)
                      (lambda (&rest a) (setq process (apply make a))))
                     ((symbol-function 'display-buffer) #'ignore)
                     ((symbol-function 'message) #'ignore))
            (revert-buffer)
            (should talktype--usage-refreshing)
            (while (process-live-p process)
              (accept-process-output process 0.1))
            (accept-process-output nil 0.1))
          (should (equal (buffer-string) "x --no-balance\ny\n"))
          (should-not talktype--usage-refreshing)
          (should (equal (line-number-at-pos) 2)))
      (delete-file file)))
  (kill-buffer "*TalkType usage*"))

(defun talktype-test--fake-process (serial refresh)
  "A finished process whose output is in a buffer; SERIAL, REFRESH as set."
  (let ((p (make-pipe-process :name "tt-fake" :noquery t
                              :buffer (generate-new-buffer " *tt-fake*"))))
    (process-put p 'talktype-serial serial)
    (process-put p 'talktype-refresh refresh)
    (delete-process p)
    p))

(ert-deftest talktype-test-usage-older-result-is-dropped ()
  (let ((buf (talktype-test--usage-buffer "new\n" nil)))
    (with-current-buffer buf (setq talktype--usage-applied 5))
    (cl-letf (((symbol-function 'message) #'ignore)
              ((symbol-function 'display-buffer) #'ignore))
      (let ((old (talktype-test--fake-process 3 t)))
        (with-current-buffer (process-buffer old) (insert "stale\n"))
        (talktype--usage-sentinel old "finished\n")))
    (with-current-buffer buf
      (should (equal (buffer-string) "new\n")))
    (kill-buffer buf)))

(ert-deftest talktype-test-usage-older-process-keeps-the-flag-of-a-newer ()
  (let ((buf (talktype-test--usage-buffer "x\n" nil))
        (newer (make-pipe-process :name "tt-newer" :noquery t)))
    (unwind-protect
        (progn
          (with-current-buffer buf (setq talktype--usage-refreshing newer))
          (talktype--usage-done (talktype-test--fake-process 1 nil))
          (with-current-buffer buf
            (should (eq talktype--usage-refreshing newer)))
          (talktype--usage-done newer)
          (with-current-buffer buf
            (should-not talktype--usage-refreshing)))
      (delete-process newer)
      (kill-buffer buf))))

(ert-deftest talktype-test-usage-flag-cleared-when-showing-fails ()
  (let ((buf (talktype-test--usage-buffer "x\n" nil))
        (p (talktype-test--fake-process 9 nil)))
    (with-current-buffer buf (setq talktype--usage-refreshing p))
    (with-current-buffer (process-buffer p) (insert "y\n"))
    (cl-letf (((symbol-function 'message) #'ignore)
              ((symbol-function 'display-buffer)
               (lambda (&rest _) (error "boom"))))
      (should-error (talktype--usage-sentinel p "finished\n")))
    (with-current-buffer buf
      (should-not talktype--usage-refreshing))
    (kill-buffer buf)))

(ert-deftest talktype-test-usage-refresh-does-not-reopen-a-closed-view ()
  (let ((buf (talktype-test--usage-buffer "x\n" nil)) shown)
    (cl-letf (((symbol-function 'display-buffer)
               (lambda (&rest _) (setq shown t))))
      (talktype--usage-show "y\n" (talktype-test--fake-process 2 t))
      (should-not shown)
      (talktype--usage-show "z\n" (talktype-test--fake-process 3 nil))
      (should shown))
    (kill-buffer buf)))

(ert-deftest talktype-test-usage-keeps-the-line-of-the-usage-buffer ()
  "The line comes from the usage buffer, not the buffer current in the sentinel."
  (let ((buf (talktype-test--usage-buffer "a\nb\nc\n" nil)))
    (with-current-buffer buf (goto-char (point-min)) (forward-line 2))
    (with-temp-buffer
      (insert "1\n2\n3\n4\n5\n6\n")
      (cl-letf (((symbol-function 'display-buffer) #'ignore))
        (talktype--usage-show "a\nb\nc\nd\n"
                              (talktype-test--fake-process 4 t))))
    (with-current-buffer buf
      (should (= (line-number-at-pos) 3)))
    ;; A shorter summary: the last line.
    (talktype--usage-show "a\nb\n" (talktype-test--fake-process 5 t))
    (with-current-buffer buf
      (should (= (line-number-at-pos) 2)))
    (kill-buffer buf)))

(ert-deftest talktype-test-usage-windows-keep-their-own-lines ()
  (let ((buf (talktype-test--usage-buffer "a\nb\nc\nd\n" nil)))
    (save-window-excursion
      (delete-other-windows)
      (let ((w1 (selected-window)) (w2 (split-window)))
        (set-window-buffer w1 buf) (set-window-buffer w2 buf)
        (set-window-point w1 (with-current-buffer buf
                              (talktype--usage-line-position 1)))
        (set-window-point w2 (with-current-buffer buf
                              (talktype--usage-line-position 3)))
        (cl-letf (((symbol-function 'display-buffer) #'ignore))
          (talktype--usage-show "a\nb\nc\nd\n"
                                (talktype-test--fake-process 6 t)))
        (with-current-buffer buf
          (should (= (line-number-at-pos (window-point w1)) 1))
          (should (= (line-number-at-pos (window-point w2)) 3)))))
    (kill-buffer buf)))

(ert-deftest talktype-test-usage-timeout-kills-a-hung-command ()
  (let* ((file (make-temp-file "talktype-usage-" nil ".sh"
                               "#!/bin/sh\nsleep 30\n"))
         (talktype-usage-command file)
         (talktype-usage-timeout 0.2)
         process)
    (unwind-protect
        (cl-letf (((symbol-function 'message) #'ignore))
          (set-file-modes file #o700)
          (setq process (talktype--usage-start nil t))
          (should (process-live-p process))
          (let ((n 0))
            (while (and (process-live-p process) (< (setq n (1+ n)) 50))
              (accept-process-output nil 0.1)))
          (should-not (process-live-p process)))
      (when (process-live-p process) (delete-process process))
      (delete-file file))))

(ert-deftest talktype-test-usage-buffer-mentions-g ()
  (talktype-test--usage-with-script "#!/bin/sh\necho hi\n")
  (with-current-buffer "*TalkType usage*"
    ;; `format-mode-line' gives "" in a batch Emacs without a frame, so
    ;; evaluate the header's own :eval form.
    (should (eq header-line-format talktype--usage-header))
    (should (string-match-p "g refreshes"
                            (eval (cadr header-line-format) t)))
    (setq talktype--usage-refreshing t)
    (should (string-match-p "refreshing"
                            (eval (cadr header-line-format) t))))
  (kill-buffer "*TalkType usage*"))

;;; talktype-test.el ends here

;;; Language (#139)

(ert-deftest talktype-test-language-reads-the-json ()
  (talktype-test--listing
      "{\"language\": \"de\", \"override\": \"de\", \"choices\": [\"de\", \"en\"], \"only\": true, \"engines\": [\"Nemotron\"], \"notes\": []}"
    (let ((talktype-profile-command "my-profile"))
      (let ((data (talktype--language)))
        (should (equal (alist-get 'language data) "de"))
        (should (eq (alist-get 'only data) t)))
      (should (equal calls '(("my-profile" "language" "--json")))))))

(ert-deftest talktype-test-language-failure-names-the-arguments ()
  (cl-letf (((symbol-function 'call-process)
             (lambda (_program _infile destination _display &rest _args)
               (with-temp-file (cadr destination) (insert "bad file"))
               1)))
    (should (equal (cadr (should-error (talktype--language) :type 'user-error))
                   "TalkType: talktype-profile language --json failed (1): bad file"))))

(ert-deftest talktype-test-read-language-offers-what-the-engine-takes ()
  (talktype-test--listing
      "{\"language\": \"de\", \"override\": \"de\", \"choices\": [\"de\", \"en\"], \"only\": true}"
    (let* (seen
           (completing-read-function
            (lambda (prompt collection _pred require-match _init _hist default &rest _)
              (setq seen (list prompt collection require-match default
                               (mapcar (plist-get completion-extra-properties
                                                  :annotation-function)
                                       collection)))
              "en")))
      (should (equal (talktype--read-language) "en"))
      (should (equal seen
                     '("TalkType language (active: de, set here): "
                       ("auto" "de" "en" "none") nil "de"
                       ("  (the engine detects it)" "  (active)" nil
                        "  (the profile's or config's language)")))))))

;; Gladia lists bare codes and `talktype-profile language' takes a
;; regional one by its language part; completion must not block it.
(ert-deftest talktype-test-read-language-takes-a-regional-code-of-a-listed-base ()
  (talktype-test--listing
      "{\"language\": \"de\", \"override\": null, \"choices\": [\"de\", \"pt\"], \"only\": true}"
    (dolist (typed '("pt-PT" "pt_PT" "de-AT" "pt"))
      (let ((completing-read-function (lambda (&rest _) typed)))
        (should (equal (talktype--read-language) typed))))))

(ert-deftest talktype-test-read-language-refuses-a-code-whose-base-is-not-listed ()
  (talktype-test--listing
      "{\"language\": \"de\", \"override\": null, \"choices\": [\"de\", \"pt\"], \"only\": true}"
    (dolist (typed '("yue" "yue-HK" "xx"))
      (let ((completing-read-function (lambda (&rest _) typed)))
        (should-error (talktype--read-language) :type 'user-error)))))

(ert-deftest talktype-test-read-language-takes-auto-and-none-when-only ()
  (talktype-test--listing
      "{\"language\": \"de\", \"override\": null, \"choices\": [\"de\"], \"only\": true}"
    (dolist (typed '("auto" "none"))
      (let ((completing-read-function (lambda (&rest _) typed)))
        (should (equal (talktype--read-language) typed))))))

(ert-deftest talktype-test-read-language-allows-any-code-when-the-engine-does ()
  (talktype-test--listing
      "{\"language\": null, \"override\": null, \"choices\": [\"de\"], \"only\": false}"
    (let* (seen
           (completing-read-function
            (lambda (prompt _collection _pred require-match _init _hist default &rest _)
              (setq seen (list prompt require-match default))
              "yue")))
      (should (equal (talktype--read-language) "yue"))
      (should (equal seen '("TalkType language (active: auto): " nil "auto"))))))

(ert-deftest talktype-test-set-language-runs-the-command-in-the-background ()
  (let ((talktype-profile-command "my-profile")
        args)
    (cl-letf (((symbol-function 'make-process)
               (lambda (&rest plist) (setq args plist) nil))
              ((symbol-function 'message) #'ignore))
      (talktype-set-language "de"))
    (should (equal (plist-get args :command) '("my-profile" "language" "de")))
    (should (eq (plist-get args :sentinel) #'talktype--profile-sentinel))
    (should (plist-get args :noquery))
    (kill-buffer (plist-get args :buffer))))

(ert-deftest talktype-test-set-language-refuses-an-empty-code ()
  (cl-letf (((symbol-function 'make-process)
             (lambda (&rest _) (error "Must not run"))))
    (should-error (talktype-set-language "") :type 'user-error)))

(ert-deftest talktype-test-set-language-reports-a-missing-command ()
  (let ((talktype-profile-command "talktype-profile-does-not-exist")
        (before (length (buffer-list))))
    (should-error (talktype-set-language "de") :type 'user-error)
    (should (= (length (buffer-list)) before))))

(ert-deftest talktype-test-set-language-shows-the-commands-output ()
  (let* ((file (make-temp-file "talktype-profile-" nil ".sh"
                               "#!/bin/sh\necho \"Language: $2. TalkType restarted.\"\n"))
         (talktype-profile-command file)
         (messages nil)
         process)
    (unwind-protect
        (progn
          (set-file-modes file #o700)
          (cl-letf* ((make (symbol-function 'make-process))
                     ((symbol-function 'make-process)
                      (lambda (&rest args) (setq process (apply make args))))
                     ((symbol-function 'message)
                      (lambda (format-string &rest args)
                        (push (apply #'format format-string args) messages))))
            (talktype-set-language "de")
            (while (process-live-p process)
              (accept-process-output process 0.1))
            (accept-process-output nil 0.1)))
      (delete-file file))
    (should (equal (nreverse messages)
                   '("TalkType: setting the language to de..."
                     "TalkType: Language: de. TalkType restarted.")))))

(ert-deftest talktype-test-next-language-cycles ()
  (let ((talktype-language-cycle '("en" "de")))
    (should (equal (talktype--next-language "en") "de"))
    (should (equal (talktype--next-language "de") "en"))
    (should (equal (talktype--next-language "fr") "en"))
    (should (equal (talktype--next-language nil) "en")))
  (let ((talktype-language-cycle '("en" "de" "auto")))
    (should (equal (talktype--next-language "de") "auto"))
    (should (equal (talktype--next-language nil) "en"))))

(ert-deftest talktype-test-toggle-language-sets-the-next-one ()
  (talktype-test--listing "{\"language\": \"en\", \"override\": null}"
    (let ((talktype-language-cycle '("en" "de"))
          set)
      (cl-letf (((symbol-function 'talktype-set-language)
                 (lambda (code) (setq set code))))
        (talktype-toggle-language))
      (should (equal set "de")))))

(ert-deftest talktype-test-toggle-language-refuses-an-empty-cycle ()
  (let ((talktype-language-cycle nil))
    (should-error (talktype-toggle-language) :type 'user-error)))

(ert-deftest talktype-test-language-cycle-default-is-english-and-german ()
  (should (equal (eval (car (get 'talktype-language-cycle 'standard-value)))
                 '("en" "de"))))

;; Devin review on #144: the CLI stores codes normalised.
(ert-deftest talktype-test-next-language-matches-codes-as-stored ()
  (let ((talktype-language-cycle '("EN" "de")))
    (should (equal (talktype--next-language "en") "de"))
    (should (equal (talktype--next-language "de") "EN")))
  (let ((talktype-language-cycle '("en_GB" "de" "AUTO")))
    (should (equal (talktype--next-language "en-GB") "de"))
    (should (equal (talktype--next-language "de") "AUTO"))
    (should (equal (talktype--next-language nil) "en_GB"))))

;; Claude review on #144: the toggle with a regional code as stored.
(ert-deftest talktype-test-toggle-language-matches-a-regional-code ()
  (talktype-test--listing "{\"language\": \"en-GB\", \"override\": \"en-GB\"}"
    (let ((talktype-language-cycle '("en_GB" "de"))
          set)
      (cl-letf (((symbol-function 'talktype-set-language)
                 (lambda (code) (setq set code))))
        (talktype-toggle-language))
      (should (equal set "de")))))

;; #158: dictated text reaches Emacs in a file, not in emacsclient's argv.
(ert-deftest talktype-test-read-file-returns-utf-8-text-and-deletes-it ()
  (let ((file (make-temp-file "talktype-test"))
        (text "Grüße \"aus\" Köln € \U0001F3A4\nzwei"))
    (let ((coding-system-for-write 'utf-8-unix))
      (write-region text nil file nil 'silent))
    (let ((coding-system-for-read 'latin-1))  ; the caller's locale is no matter
      (should (equal (talktype-read-file file) text)))
    (should-not (file-exists-p file))))

(ert-deftest talktype-test-read-file-gives-the-text-to-append ()
  (talktype-test--in-buffer "Hallo "
    (let ((file (make-temp-file "talktype-test")))
      (write-region "(kill-emacs) \"" nil file nil 'silent)
      (talktype-begin)
      (talktype-append (talktype-read-file file))
      (should (equal (buffer-string) "Hallo (kill-emacs) \"")))))

(ert-deftest talktype-test-read-file-deletes-an-unreadable-file ()
  (let ((file (make-temp-file "talktype-test")))
    (cl-letf (((symbol-function 'insert-file-contents)
               (lambda (&rest _) (error "no"))))
      (should-error (talktype-read-file file)))
    (should-not (file-exists-p file))))

;;; talktype-mode: the status in the mode line (#183)

(defconst talktype-test--listing
  "{\"active\": \"api/gemini-live\", \"state\": \"link\", \"profiles\": [], \"groups\": {},
    \"language\": {\"language\": \"de\", \"override\": \"de\", \"choices\": [\"de\", \"en\"]}}"
  "What `talktype-profile --json' prints, shortened.")

(defmacro talktype-test--status (&rest body)
  "Run BODY with an empty status and `talktype-mode' off afterwards.
The config directory is a fresh temporary one, the service command a
stub: no test reads the user's files or asks the real systemd."
  (declare (indent 0))
  `(let ((talktype-config-directory (make-temp-file "talktype-config-" t))
         (talktype-service-command '("sh" "-c" "echo active"))
         (talktype-profile-command "talktype-profile-does-not-exist")
         (talktype-status-interval 3600)
         (talktype--service-state nil)
         (talktype--status-listing nil))
     (unwind-protect
         (progn ,@body)
       (talktype-mode -1)
       (delete-directory talktype-config-directory t))))

(defun talktype-test--wait-for-status ()
  "Wait until no status process runs any more and their sentinels ran."
  (let ((deadline (+ (float-time) 10)))
    (while (and (seq-some (lambda (entry) (process-live-p (cdr entry)))
                          talktype--status-processes)
                (< (float-time) deadline))
      (accept-process-output nil 0.05))
    (accept-process-output nil 0.05)))

(ert-deftest talktype-test-status-text-shows-profile-and-language ()
  (talktype-test--status
    (should (equal (talktype--status-text) " TT:?"))
    (talktype--status-take-listing talktype-test--listing 0)
    (should (equal (talktype--status-text) " TT:Gem/de"))
    (talktype--status-take-service "active\n" 0)
    (should (equal (talktype--status-text) " TT:Gem/de"))
    (talktype--status-take-service "inactive\n" 3)
    (should (equal (talktype--status-text) " TT:off"))
    (talktype--status-take-service "failed\n" 3)
    (should (equal (talktype--status-text) " TT:off"))))

(ert-deftest talktype-test-status-text-names-auto-none-and-unknown ()
  (talktype-test--status
    (talktype--status-take-listing
     "{\"active\": null, \"state\": \"none\", \"language\": {\"language\": null}}" 0)
    (should (equal (talktype--status-text) " TT:none/auto"))
    (talktype--status-take-listing
     "{\"active\": \"api\", \"state\": \"missing\", \"language\": {\"language\": \"en\"}}" 0)
    (should (equal (talktype--status-text) " TT:none/en"))
    (talktype--status-take-listing
     "{\"active\": \"api\", \"state\": \"link\", \"language\": {\"language\": null, \"error\": \"bad\"}}" 0)
    (should (equal (talktype--status-text) " TT:api/?"))
    ;; A command that fails or prints no JSON: unknown, never an error.
    (talktype--status-take-listing "not json" 0)
    (should (equal (talktype--status-text) " TT:?"))
    (talktype--status-take-listing talktype-test--listing 1)
    (should (equal (talktype--status-text) " TT:?"))
    ;; No systemctl: the service state is unknown, the rest still shows.
    (talktype--status-take-listing talktype-test--listing 0)
    (talktype--status-take-service nil nil)
    (should (equal (talktype--status-text) " TT:Gem/de"))))

(defconst talktype-test--menu-listing
  "{\"active\": \"api/gemini-live\", \"state\": \"link\",
    \"profiles\": [\"api/gemini-live\", \"api/openai-live\", \"local/parakeet\"],
    \"groups\": {\"api\": [\"api/gemini-live\", \"api/openai-live\"],
                 \"local\": [\"local/parakeet\"]},
    \"language\": {\"language\": \"de\", \"choices\": [\"de\", \"en\"]}}"
  "A listing with groups, for the menu's tests.")

(defun talktype-test--menu-find (items label)
  "The item or submenu of ITEMS (an easy-menu list) named LABEL."
  (seq-find (lambda (i)
              (or (and (vectorp i) (equal (aref i 0) label))
                  (and (consp i) (equal (car i) label))))
            items))

(defun talktype-test--menu-run (item)
  "Evaluate the callback of the easy-menu ITEM vector."
  (let ((callback (aref item 1)))
    (if (symbolp callback) (funcall callback) (eval callback t))))

(ert-deftest talktype-test-menu-profiles-grouped-active-ticked ()
  (talktype-test--status
    (talktype--status-take-listing talktype-test--menu-listing 0)
    (let* ((menu (cdr (talktype--status-menu)))
           (profile (talktype-test--menu-find menu "Profile"))
           (api (talktype-test--menu-find (cdr profile) "api"))
           (local (talktype-test--menu-find (cdr profile) "local"))
           (gemini (talktype-test--menu-find (cdr api) "gemini-live"))
           (openai (talktype-test--menu-find (cdr api) "openai-live"))
           (none (talktype-test--menu-find (cdr profile) "none")))
      (should api) (should local)
      (should (= 1 (length (cdr local))))
      (should (plist-get (cddr (append gemini nil)) :selected))
      (should-not (plist-get (cddr (append openai nil)) :selected))
      (should-not (plist-get (cddr (append none nil)) :selected))
      (let (called)
        (cl-letf (((symbol-function 'talktype-switch-profile)
                   (lambda (name) (setq called name))))
          (talktype-test--menu-run openai))
        (should (equal called "api/openai-live"))))))

(ert-deftest talktype-test-menu-languages-current-ticked ()
  (talktype-test--status
    (talktype--status-take-listing talktype-test--menu-listing 0)
    (let* ((menu (cdr (talktype--status-menu)))
           (language (talktype-test--menu-find menu "Language"))
           (items (seq-filter #'vectorp (cdr language))))
      (should (equal (mapcar (lambda (i) (aref i 0)) items)
                     '("auto" "de" "en" "none")))
      (should (equal (mapcar (lambda (i) (plist-get (cddr (append i nil)) :selected))
                             items)
                     '(nil t nil nil)))
      (let (called)
        (cl-letf (((symbol-function 'talktype-set-language)
                   (lambda (code) (setq called code))))
          (talktype-test--menu-run (talktype-test--menu-find items "none")))
        (should (equal called "none")))
      (let (called)
        (cl-letf (((symbol-function 'talktype-set-language)
                   (lambda (code) (setq called code))))
          (talktype-test--menu-run (talktype-test--menu-find items "en")))
        (should (equal called "en"))))))

(ert-deftest talktype-test-menu-other-items-call-their-commands ()
  (talktype-test--status
    (talktype--status-take-listing talktype-test--menu-listing 0)
    (let ((menu (cdr (talktype--status-menu))))
      (dolist (case '(("Usage and cost" . talktype-usage)
                      ("Services" . talktype-status-click)
                      ("Reload logos" . talktype-reload-icons)
                      ("Fetch logos" . talktype-fetch-icons)))
        (should (eq (aref (talktype-test--menu-find menu (car case)) 1)
                    (cdr case))))
      (let ((off (talktype-test--menu-find menu "Turn off the lighter"))
            (seen nil))
        (cl-letf (((symbol-function 'talktype-mode)
                   (lambda (arg) (setq seen arg))))
          (talktype-test--menu-run off))
        (should (equal seen -1))))))

(ert-deftest talktype-test-menu-not-read-yet-runs-no-process ()
  (talktype-test--status
    (let ((menu (cdr (talktype--status-menu))))
      (dolist (label '("Profile" "Language"))
        (let ((items (cdr (talktype-test--menu-find menu label))))
          (should (= 1 (length items)))
          (should (equal (aref (car items) 0) "not read yet"))
          (should (eq (plist-get (cddr (append (car items) nil)) :active) nil)))))
    (let ((before (process-list)))
      (talktype--menu-keymap)
      (should (equal before (process-list))))))

(ert-deftest talktype-test-menu-keymap-is-a-keymap ()
  (talktype-test--status
    (talktype--status-take-listing talktype-test--menu-listing 0)
    (should (keymapp (talktype--menu-keymap)))))

(ert-deftest talktype-test-lighter-binds-mouse-1-and-3-to-the-menu ()
  (talktype-test--status
    (let* ((lighter (talktype--status-lighter))
           (map (get-text-property 1 'local-map lighter)))
      (should (eq (lookup-key map [mode-line mouse-1]) #'talktype-status-menu))
      (should (eq (lookup-key map [mode-line mouse-3]) #'talktype-status-menu))
      (should (string-match-p "mouse-1: menu"
                              (get-text-property 1 'help-echo lighter))))))

(ert-deftest talktype-test-dispatch-suffixes-call-the-same-commands ()
  (should (commandp #'talktype-dispatch))
  (should (eq (lookup-key talktype-command-map "d") #'talktype-dispatch))
  (let ((commands (mapcar #'caddr talktype--dispatch-suffixes)))
    (dolist (command '(talktype-switch-profile talktype-set-language
                       talktype-usage talktype-status-click
                       talktype-reload-icons talktype-fetch-icons))
      (should (memq command commands)))
    (dolist (command commands)
      (should (commandp command)))))

(ert-deftest talktype-test-dispatch-falls-back-to-the-popup-menu ()
  (talktype-test--status
    (let (popped)
      (cl-letf (((symbol-function 'require)
                 (lambda (feature &rest _) (not (eq feature 'transient))))
                ((symbol-function 'popup-menu)
                 (lambda (menu &rest _) (setq popped menu))))
        (talktype-dispatch))
      (should (keymapp popped)))))

(ert-deftest talktype-test-menu-top-level-profiles-get-a-label ()
  (talktype-test--status
    (talktype--status-take-listing
     "{\"active\": \"work\", \"state\": \"link\", \"profiles\": [\"work\"],
       \"groups\": {\"\": [\"work\"]},
       \"language\": {\"language\": null, \"choices\": [\"en\"]}}" 0)
    (let* ((profile (talktype-test--menu-find
                     (cdr (talktype--status-menu)) "Profile"))
           (labels (mapcar (lambda (i) (if (consp i) (car i) i)) (cdr profile))))
      (should-not (member "" labels))
      (let ((top (talktype-test--menu-find (cdr profile) "Top-level profiles")))
        (should (equal (aref (cadr top) 0) "work"))))))

(ert-deftest talktype-test-menu-language-error-ticks-nothing ()
  (talktype-test--status
    (talktype--status-take-listing
     "{\"active\": null, \"state\": \"none\", \"profiles\": [],
       \"language\": {\"language\": null, \"choices\": [\"en\"],
                      \"error\": \"cannot read\"}}" 0)
    (let ((items (cdr (talktype-test--menu-find
                       (cdr (talktype--status-menu)) "Language"))))
      (should-not (seq-some (lambda (i) (plist-get (cddr (append i nil)) :selected))
                            items)))))

(ert-deftest talktype-test-menu-language-ticks-a-regional-current ()
  (talktype-test--status
    (talktype--status-take-listing
     "{\"active\": null, \"state\": \"none\", \"profiles\": [],
       \"language\": {\"language\": \"en-GB\", \"choices\": [\"de\", \"en\"]}}" 0)
    (let* ((items (seq-filter #'vectorp
                              (cdr (talktype-test--menu-find
                                    (cdr (talktype--status-menu)) "Language"))))
           (names (mapcar (lambda (i) (aref i 0)) items)))
      (should (equal names '("auto" "en-GB" "de" "en" "none")))
      (should (equal (seq-filter
                      (lambda (i) (plist-get (cddr (append i nil)) :selected))
                      items)
                     (list (talktype-test--menu-find items "en-GB")))))))

(ert-deftest talktype-test-menu-language-stale-current-not-offered ()
  (talktype-test--status
    (talktype--status-take-listing
     "{\"active\": null, \"state\": \"none\", \"profiles\": [],
       \"language\": {\"language\": \"yue\", \"choices\": [\"en\"],
                      \"stale\": [\"Nemotron\"]}}" 0)
    (let ((names (mapcar (lambda (i) (aref i 0))
                         (seq-filter #'vectorp
                                     (cdr (talktype-test--menu-find
                                           (cdr (talktype--status-menu))
                                           "Language"))))))
      (should (equal names '("auto" "en" "none"))))))

(ert-deftest talktype-test-menu-regular-profile-file-disables-profiles ()
  (talktype-test--status
    (talktype--status-take-listing
     "{\"active\": null, \"state\": \"file\", \"profiles\": [\"work\"],
       \"language\": {\"language\": null, \"choices\": [\"en\"]}}" 0)
    (let ((items (seq-filter #'vectorp
                             (cdr (talktype-test--menu-find
                                   (cdr (talktype--status-menu)) "Profile")))))
      (should items)
      (dolist (i items)
        (should-not (plist-get (cddr (append i nil)) :active))
        (should-not (plist-get (cddr (append i nil)) :selected))))))

(ert-deftest talktype-test-menu-keymap-holds-the-actions ()
  (talktype-test--status
    (talktype--status-take-listing talktype-test--menu-listing 0)
    (let ((text (format "%S" (talktype--menu-keymap))))
      (dolist (label '("Profile" "Language" "Usage and cost" "Services"
                       "Reload logos" "Turn off the lighter"))
        (should (string-match-p (regexp-quote label) text))))))

(ert-deftest talktype-test-dispatch-defines-the-transient-on-first-use ()
  (skip-unless (require 'transient nil t))
  (let (shown)
    (when (fboundp 'talktype--transient) (fmakunbound 'talktype--transient))
    (unwind-protect
        (cl-letf (((symbol-function 'transient-setup)
                   (lambda (name &rest _) (setq shown name))))
          (talktype-dispatch)
          (should (fboundp 'talktype--transient))
          (should (eq shown 'talktype--transient)))
      (fmakunbound 'talktype--transient))))

(ert-deftest talktype-test-menu-opening-reads-the-status-again ()
  (talktype-test--status
    (let (refreshed popped)
      (cl-letf (((symbol-function 'talktype--status-refresh)
                 (lambda (&rest args) (setq refreshed (list args))))
                ((symbol-function 'popup-menu)
                 (lambda (&rest args) (setq popped args))))
        (talktype-status-menu 'event))
      (should (equal refreshed '(nil)))
      (should (eq (cadr popped) 'event)))))

(ert-deftest talktype-test-dispatch-fallback-pops-up-at-point ()
  (talktype-test--status
    (let (popped)
      (cl-letf (((symbol-function 'require)
                 (lambda (feature &rest _) (not (eq feature 'transient))))
                ((symbol-function 'posn-at-point) (lambda (&rest _) 'at-point))
                ((symbol-function 'popup-menu)
                 (lambda (_menu &optional position) (setq popped position))))
        (talktype-dispatch))
      (should (eq popped 'at-point)))))

(ert-deftest talktype-test-dispatch-opens-the-transient ()
  (skip-unless (require 'transient nil t))
  (let (shown)
    (cl-letf (((symbol-function 'talktype--transient)
               (lambda () (setq shown t))))
      (talktype-dispatch))
    (should shown)))

(ert-deftest talktype-test-status-click-opens-daemons ()
  (talktype-test--status
    (let (called)
      (cl-letf (((symbol-function 'daemons) (lambda () (interactive) (setq called t))))
        (talktype-status-click))
      (should called))))

(ert-deftest talktype-test-mode-adds-and-removes-its-mode-line-element ()
  (talktype-test--status
    (let ((before (default-value 'global-mode-string)))
      (talktype-mode 1)
      (should (member talktype--status-element (default-value 'global-mode-string)))
      (talktype-mode 1)                 ; twice on: still one element
      (should (= 1 (cl-count talktype--status-element
                             (default-value 'global-mode-string) :test #'equal)))
      (talktype-mode -1)
      (should-not (member talktype--status-element
                          (default-value 'global-mode-string)))
      (should (equal (delete talktype--status-element
                             (copy-sequence (default-value 'global-mode-string)))
                     (if (listp before) before (list before)))))))

(ert-deftest talktype-test-mode-reads-the-status-in-the-background ()
  (talktype-test--status
    (let ((script (make-temp-file "talktype-profile-" nil ".sh"
                                  (format "#!/bin/sh\ncat <<'END'\n%s\nEND\n"
                                          talktype-test--listing))))
      (unwind-protect
          (let ((talktype-profile-command script)
                (talktype-service-command '("sh" "-c" "echo inactive; exit 3")))
            (set-file-modes script #o700)
            (talktype-mode 1)
            (talktype-test--wait-for-status)
            (should (equal (talktype--status-text) " TT:off"))
            (let ((talktype-service-command '("sh" "-c" "echo active")))
              (talktype--status-refresh)
              (talktype-test--wait-for-status))
            (should (equal (talktype--status-text) " TT:Gem/de")))
        (delete-file script)))))

(ert-deftest talktype-test-mode-runs-no-status-process-twice-at-once ()
  (talktype-test--status
    (let ((started nil))
      (cl-letf* ((make (symbol-function 'make-process))
                 ((symbol-function 'make-process)
                  (lambda (&rest args)
                    (push (plist-get args :command) started)
                    (apply make args))))
        (let ((talktype-service-command '("sh" "-c" "sleep 0.3; echo active")))
          (talktype-mode 1)
          (talktype--status-refresh)
          (talktype--status-refresh)
          (should (= 1 (cl-count talktype-service-command started :test #'equal)))
          ;; Asked again while it ran: it runs once more afterwards.
          (talktype-test--wait-for-status)
          (talktype-test--wait-for-status)
          (should (= 2 (cl-count talktype-service-command started :test #'equal))))))))

(ert-deftest talktype-test-mode-off-leaves-no-timer-watch-or-process ()
  (talktype-test--status
    (let ((talktype-service-command '("sh" "-c" "sleep 5; echo active")))
      (talktype-mode 1)
      (should (timerp talktype--status-timer))
      (when (featurep 'file-notify)
        (should talktype--status-watch))
      (let ((processes (mapcar #'cdr talktype--status-processes)))
        (should (seq-some #'process-live-p processes))
        (talktype-mode -1)
        (should-not talktype--status-timer)
        (should-not talktype--status-watch)
        (should-not talktype--status-processes)
        (should-not (seq-some #'process-live-p processes))
        (should-not (memq talktype--status-timer timer-list))
        ;; What a killed process reports afterwards changes nothing.
        (accept-process-output nil 0.1)
        (should-not talktype--service-state)))))

(ert-deftest talktype-test-mode-starts-without-the-config-directory ()
  (talktype-test--status
    (let ((talktype-config-directory "/nonexistent/talktype"))
      (talktype-mode 1)
      (should talktype-mode)
      (should-not talktype--status-watch))))

(ert-deftest talktype-test-mode-refreshes-when-a-watched-file-changes ()
  (talktype-test--status
    (let ((refreshed 0))
      (cl-letf (((symbol-function 'talktype--status-refresh)
                 (lambda (&rest _) (cl-incf refreshed))))
        (talktype--status-file-changed
         (list 'descriptor 'changed
               (expand-file-name "language.yaml" talktype-config-directory)))
        (talktype--status-file-changed
         (list 'descriptor 'renamed
               (expand-file-name "tmp123" talktype-config-directory)
               (expand-file-name "profile.yaml" talktype-config-directory)))
        (talktype--status-file-changed
         (list 'descriptor 'changed
               (expand-file-name "history.jsonl" talktype-config-directory)))
        (should (= refreshed 2))))))

(ert-deftest talktype-test-mode-refreshes-after-a-profile-switch ()
  (talktype-test--status
    (let ((refreshed 0))
      (cl-letf (((symbol-function 'talktype--status-refresh)
                 (lambda (&rest _) (cl-incf refreshed)))
                ((symbol-function 'message) #'ignore))
        (talktype-test--switch-with-script "#!/bin/sh\necho switched\n"))
      (should (= refreshed 1)))))

(ert-deftest talktype-test-mode-file-notify-reaches-the-refresh ()
  (skip-unless (and (require 'filenotify nil t) file-notify--library))
  (talktype-test--status
    (let ((refreshed 0))
      (cl-letf (((symbol-function 'talktype--status-refresh)
                 (lambda (&rest _) (cl-incf refreshed))))
        (talktype-mode 1)
        (setq refreshed 0)
        (write-region "language: de\n" nil
                      (expand-file-name "language.yaml" talktype-config-directory))
        (let ((deadline (+ (float-time) 5)))
          ;; file-notify events are special events: read-event handles
          ;; them, accept-process-output does not in batch mode.
          (while (and (= refreshed 0) (< (float-time) deadline))
            (read-event nil nil 0.05)))
        (should (> refreshed 0))))))

(ert-deftest talktype-test-mode-sees-a-profile-link-replaced-by-rename ()
  ;; #246: the credit fallback replaces profile.yaml the way
  ;; `talktype-profile use' does, a new link renamed over the old one.
  (skip-unless (and (require 'filenotify nil t) file-notify--library))
  (talktype-test--status
    (let ((refreshed 0)
          (dir (expand-file-name talktype-config-directory)))
      (make-directory (expand-file-name "profiles" dir) t)
      (make-symbolic-link "profiles/a.yaml" (expand-file-name "profile.yaml" dir) t)
      (cl-letf (((symbol-function 'talktype--status-refresh)
                 (lambda (&rest _) (cl-incf refreshed))))
        (talktype-mode 1)
        (setq refreshed 0)
        (make-symbolic-link "profiles/b.yaml" (expand-file-name ".profile.yaml.1" dir) t)
        (rename-file (expand-file-name ".profile.yaml.1" dir)
                     (expand-file-name "profile.yaml" dir) t)
        (let ((deadline (+ (float-time) 5)))
          (while (and (= refreshed 0) (< (float-time) deadline))
            (read-event nil nil 0.05)))
        (should (> refreshed 0))))))

(ert-deftest talktype-test-dictation-works-with-the-mode-off ()
  (talktype-mode -1)
  (talktype-test--in-buffer "Hallo "
    (talktype-begin)
    (talktype-append "Welt")
    (talktype-set-tail " und")
    (talktype-end)
    (should (equal (buffer-string) "Hallo Welt"))))

(ert-deftest talktype-test-command-map-binds-the-commands ()
  (should (eq (lookup-key talktype-command-map "p") #'talktype-switch-profile))
  (should (eq (lookup-key talktype-command-map "l") #'talktype-set-language))
  (should (eq (lookup-key talktype-command-map "t") #'talktype-toggle-language))
  (should (eq (lookup-key talktype-command-map "u") #'talktype-usage))
  (should (eq (lookup-key talktype-command-map "z") #'talktype-undo-last))
  ;; Unbound by default: the mode's own map stays empty.
  (should (equal talktype-mode-map (make-sparse-keymap))))

;; Review of #184

(ert-deftest talktype-test-mode-refuses-a-bad-interval-cleanly ()
  (talktype-test--status
    (let ((before (copy-sequence (default-value 'global-mode-string))))
      (dolist (interval '(0 -5 nil "30"))
        (let ((talktype-status-interval interval))
          (should-error (talktype-mode 1) :type 'user-error)
          (should-not talktype-mode)
          (should-not talktype--status-timer)
          (should-not talktype--status-watch)
          (should-not talktype--status-processes)
          (should (equal (default-value 'global-mode-string) before)))))
    (should-not (widget-apply (widget-convert (get 'talktype-status-interval
                                                   'custom-type))
                              :match 0))
    (should (widget-apply (widget-convert (get 'talktype-status-interval
                                               'custom-type))
                          :match 30))))

(ert-deftest talktype-test-status-text-counts-refreshing-as-running ()
  (talktype-test--status
    (talktype--status-take-listing talktype-test--listing 0)
    (dolist (state '("active" "activating" "reloading" "refreshing"))
      (talktype--status-take-service state 0)
      (should (equal (talktype--status-text) " TT:Gem/de")))))

(ert-deftest talktype-test-mode-tick-watches-a-directory-made-later ()
  (skip-unless (and (require 'filenotify nil t) file-notify--library))
  (talktype-test--status
    (let* ((parent talktype-config-directory)
           (talktype-config-directory (expand-file-name "later" parent))
           (refreshed nil))
      (cl-letf (((symbol-function 'talktype--status-refresh)
                 (lambda (&optional service-only) (push service-only refreshed))))
        (talktype-mode 1)
        (should-not talktype--status-watch)
        (talktype--status-tick)
        ;; No watch: the tick reads the profile too.
        (should (equal (car refreshed) nil))
        (make-directory talktype-config-directory)
        (talktype--status-tick)
        (should talktype--status-watch)
        (should (file-notify-valid-p talktype--status-watch))
        ;; The watch dies with its directory: the next tick sets it up again.
        (let ((old talktype--status-watch))
          (file-notify-rm-watch old)
          (talktype--status-tick)
          (should talktype--status-watch)
          (should-not (eq talktype--status-watch old))
          (should (file-notify-valid-p talktype--status-watch)))
        (setq refreshed nil)
        (talktype--status-tick)
        (should (equal refreshed '(t)))))))

(ert-deftest talktype-test-mode-off-leaves-no-stderr-process ()
  (talktype-test--status
    (let ((talktype-service-command '("sh" "-c" "sleep 5; echo active")))
      (talktype-mode 1)
      (should (seq-some (lambda (p) (string-prefix-p "talktype-" (process-name p)))
                        (process-list)))
      (talktype-mode -1)
      (should-not (seq-some (lambda (p) (string-prefix-p "talktype-" (process-name p)))
                            (process-list)))
      (should-not (seq-some (lambda (b) (string-prefix-p " *talktype-" (buffer-name b)))
                            (buffer-list))))))

(ert-deftest talktype-test-mode-names-a-missing-command-once ()
  (talktype-test--status
    (let ((messages nil)
          (talktype-service-command '("talktype-no-such-systemctl" "is-active")))
      (cl-letf (((symbol-function 'message)
                 (lambda (format-string &rest args)
                   (push (apply #'format format-string args) messages))))
        (talktype-mode 1)
        (talktype--status-refresh)
        (talktype--status-refresh))
      (should (= 1 (cl-count-if (lambda (m) (string-match-p "talktype-no-such-systemctl" m))
                                messages)))
      (should (= 1 (cl-count-if (lambda (m) (string-match-p "talktype-profile-does-not-exist" m))
                                messages)))
      (should (equal (talktype--status-text) " TT:?")))))

(ert-deftest talktype-test-status-click-without-daemons-shows-a-message ()
  (talktype-test--status
    (let ((shown nil))
      (cl-letf (((symbol-function 'fboundp)
                 (lambda (f) (and (not (eq f 'daemons)) (functionp f))))
                ((symbol-function 'message)
                 (lambda (format-string &rest args)
                   (setq shown (apply #'format format-string args)))))
        (talktype--status-take-service "inactive" 3)
        (talktype-status-click))
      (should (string-match-p "service inactive" shown)))))

(ert-deftest talktype-test-status-text-shows-off-for-inactive-with-exit-3 ()
  (talktype-test--status
    (talktype--status-take-listing talktype-test--listing 0)
    (talktype--status-take-service "inactive\n" 3)
    (should (equal (talktype--status-text) " TT:off"))))

;;; #196: a shorter lighter

(defun talktype-test--lighter-for (active &optional language)
  "The status text for profile ACTIVE (a path) and LANGUAGE (default de)."
  (let ((talktype--service-state "active")
        (talktype--status-listing
         `((active . ,active) (state . "link")
           (language . ((language . ,(or language "de")))))))
    (talktype--status-text)))

(ert-deftest talktype-test-status-abbreviates-the-default-profiles ()
  (dolist (case '(("api/elevenlabs-live" . " TT:11L/de")
                  ("api/deepgram-live" . " TT:DG/de")
                  ("api/gemini-live" . " TT:Gem/de")
                  ("api/mistral-live" . " TT:Mis/de")
                  ("api/openai-live" . " TT:OAI/de")
                  ("api/openai-after-stop" . " TT:OAI·stop/de")
                  ("api/mistral-after-stop" . " TT:Mis·stop/de")
                  ("api/openai-phrases" . " TT:OAI-phrases/de")
                  ("mixed/nemotron-openai" . " TT:Nem-OAI/de")
                  ("local/parakeet" . " TT:Pk/de")
                  ("local/nemotron" . " TT:Nem/de")
                  ("api/speechmatics-live" . " TT:SM/de")
                  ("api/soniox-live" . " TT:Snx/de")
                  ("api/speechmatics-after-stop" . " TT:SM·stop/de")
                  ("api/assemblyai-live" . " TT:AAI/de")
                  ("api/gladia-live" . " TT:Gla/de")
                  ("work/custom" . " TT:custom/de")))
    (should (equal (talktype-test--lighter-for (car case)) (cdr case)))))

(ert-deftest talktype-test-status-abbreviations-nil-keeps-full-names ()
  (let ((talktype-status-abbreviations nil))
    (should (equal (talktype-test--lighter-for "api/elevenlabs-live")
                   " TT:elevenlabs-live/de"))
    (should (equal (talktype-test--lighter-for "api/openai-after-stop" "en")
                   " TT:openai-after-stop/en"))))

(ert-deftest talktype-test-status-abbreviation-to-nothing-keeps-the-name ()
  (let ((talktype-status-abbreviations '(("\\`.*\\'" . ""))))
    (should (equal (talktype-test--lighter-for "api/gemini-live")
                   " TT:gemini-live/de")))
  ;; An icon as replacement is shown as given.
  (let ((talktype-status-abbreviations '(("-live\\'" . "") ("gemini" . "✦"))))
    (should (equal (talktype-test--lighter-for "api/gemini-live") " TT:✦/de"))))

(ert-deftest talktype-test-status-abbreviation-leaves-off-unknown-and-none ()
  (talktype-test--status
    (should (equal (talktype--status-text) " TT:?"))
    (talktype--status-take-listing
     "{\"active\": null, \"state\": \"none\", \"language\": {\"language\": null}}" 0)
    (should (equal (talktype--status-text) " TT:none/auto"))
    (talktype--status-take-service "inactive\n" 3)
    (should (equal (talktype--status-text) " TT:off"))))

(ert-deftest talktype-test-status-tooltip-names-the-full-profile ()
  (talktype-test--status
    (should (string-match-p
             "mouse-1"
             (get-text-property 1 'help-echo (talktype--status-lighter))))
    (talktype--status-take-listing talktype-test--listing 0)
    (let ((echo (get-text-property 1 'help-echo (talktype--status-lighter))))
      (should (equal echo "TalkType: api/gemini-live, language de; mouse-1: menu")))
    (talktype--status-take-service "inactive\n" 3)
    (should (string-match-p
             "not running"
             (get-text-property 1 'help-echo (talktype--status-lighter))))))

(ert-deftest talktype-test-status-bad-abbreviation-shows-the-full-name ()
  ;; A value set with setq, not Customize: never an error at redisplay.
  (let ((talktype-status-abbreviations '(("[" . "x"))))
    (should (equal (talktype-test--lighter-for "api/gemini-live")
                   " TT:gemini-live/de")))
  (let ((talktype-status-abbreviations '(("gemini" . nil))))
    (should (equal (talktype-test--lighter-for "api/gemini-live")
                   " TT:gemini-live/de")))
  (let ((talktype-status-abbreviations 'not-a-list))
    (should (equal (talktype-test--lighter-for "api/gemini-live")
                   " TT:gemini-live/de"))))

(ert-deftest talktype-test-status-abbreviations-apply-in-order ()
  (let ((talktype-status-abbreviations
         (reverse (default-value 'talktype-status-abbreviations))))
    ;; openai first, then "-after-stop\\'" still matches the end.
    (should (equal (talktype-test--lighter-for "api/openai-after-stop")
                   " TT:OAI·stop/de")))
  (let ((talktype-status-abbreviations '(("-live\\'" . "") ("gemini-live" . "G"))))
    ;; The first rule already took "-live": the second finds nothing.
    (should (equal (talktype-test--lighter-for "api/gemini-live")
                   " TT:gemini/de"))))

(ert-deftest talktype-test-status-default-rules-leaving-nothing ()
  (should (equal (talktype-test--lighter-for "-live") " TT:-live/de"))
  (should (equal (talktype-test--lighter-for "openai") " TT:OAI/de")))

(ert-deftest talktype-test-status-no-profile-is-never-abbreviated ()
  (talktype-test--status
    (let ((talktype-status-abbreviations '(("\\`.*\\'" . "✦"))))
      (talktype--status-take-listing talktype-test--listing 0)
      (should (equal (talktype--status-text) " TT:✦/de"))
      (talktype--status-take-listing
       "{\"active\": null, \"state\": \"none\", \"language\": {\"language\": \"de\"}}" 0)
      (should (equal (talktype--status-text) " TT:none/de"))
      (should (equal (get-text-property 1 'help-echo (talktype--status-lighter))
                     "TalkType: no profile, language de; mouse-1: menu")))))

(ert-deftest talktype-test-status-tooltip-before-anything-is-read ()
  (talktype-test--status
    (should (equal (get-text-property 1 'help-echo (talktype--status-lighter))
                   "TalkType: profile and language not read yet; mouse-1: menu"))))

;;; Provider logos in the lighter (#198)

(defconst talktype-test--png
  (concat "\211PNG\r\n\032\n" "\0\0\0\rIHDR" (make-string 17 ?\0)
          "\0\0\0\0IEND\256B`\202")
  "A PNG as `talktype--icon-type' checks it: signature, IHDR first, IEND last.")

(defmacro talktype-test--icons (graphic &rest body)
  "Run BODY with logos for DG and OAI cached in a fresh directory.
GRAPHIC is what `display-graphic-p' says.  Images are fake lists, since
batch Emacs shows none; `created' counts `create-image' calls."
  (declare (indent 1))
  `(let* ((dir (make-temp-file "talktype-icons" t))
          (talktype-icon-directory (file-name-as-directory dir))
          (talktype-status-icons t)
          (talktype-status-icon-height 16)
          (talktype--status-icons (make-hash-table :test #'equal))
          (talktype--status-matrices (make-hash-table :test #'equal))
          (created 0))
     (ignore created)
     (unwind-protect
         (progn
           (with-temp-file (expand-file-name "DG.svg" dir) (insert "<svg></svg>"))
           (with-temp-file (expand-file-name "OAI.png" dir) (insert "png"))
           (with-temp-file (expand-file-name "Nem.svg" dir) (insert "<svg></svg>"))
           (cl-letf (((symbol-function 'display-graphic-p) (lambda (&rest _) ,graphic))
                     ((symbol-function 'image-type-available-p) (lambda (_) t))
                     ((symbol-function 'create-image)
                      (lambda (file type _data-p &rest props)
                        (setq created (1+ created))
                        (append (list 'image :type type :file file) props))))
             ,@body))
       (delete-directory dir t))))

(defun talktype-test--lighter-in-frame (active)
  "The lighter, as the mode line shows it, for profile ACTIVE."
  (let ((talktype--service-state "active")
        (talktype--status-listing
         `((active . ,active) (state . "link")
           (language . ((language . "de"))))))
    (talktype--status-lighter)))

(ert-deftest talktype-test-status-icon-replaces-the-abbreviation ()
  (talktype-test--icons t
    (let ((lighter (talktype-test--lighter-in-frame "api/deepgram-live")))
      ;; The text stays: a frame without images shows it.
      (should (equal (substring-no-properties lighter) " TT:DG/de"))
      (let ((image (get-text-property 4 'display lighter)))
        (should (eq (car image) 'image))
        (should (eq (plist-get (cdr image) :type) 'svg))
        (should (equal (plist-get (cdr image) :file)
                       (expand-file-name "DG.svg" talktype-icon-directory)))
        (should (eq (plist-get (cdr image) :ascent) 'center))
        (should (equal (plist-get (cdr image) :height) 16))
        (should (eq (get-text-property 5 'display lighter) image)))
      ;; The language and the prefix stay text, the tooltip the full path.
      (should-not (get-text-property 1 'display lighter))
      (should-not (get-text-property 7 'display lighter))
      (should (equal (get-text-property 7 'help-echo lighter)
                     "TalkType: api/deepgram-live, language de; mouse-1: menu")))))

(ert-deftest talktype-test-status-icons-for-a-mixed-profile ()
  (talktype-test--icons t
    (let ((lighter (talktype-test--lighter-in-frame "mixed/nemotron-openai")))
      (should (equal (substring-no-properties lighter) " TT:Nem-OAI/de"))
      (should (eq (plist-get (cdr (get-text-property 4 'display lighter)) :type) 'svg))
      (should-not (get-text-property 7 'display lighter))
      (should (eq (plist-get (cdr (get-text-property 8 'display lighter)) :type) 'png)))))

(ert-deftest talktype-test-status-icon-text-without-a-file ()
  (talktype-test--icons t
    (let ((lighter (talktype-test--lighter-in-frame "api/elevenlabs-live")))
      (should (equal (substring-no-properties lighter) " TT:11L/de"))
      (should-not (text-property-not-all 0 (length lighter) 'display nil lighter)))))

(ert-deftest talktype-test-status-icon-text-in-a-text-terminal ()
  (talktype-test--icons nil
    (let ((lighter (talktype-test--lighter-in-frame "api/deepgram-live")))
      (should (equal (substring-no-properties lighter) " TT:DG/de"))
      (should-not (text-property-not-all 0 (length lighter) 'display nil lighter)))))

(ert-deftest talktype-test-status-icons-off ()
  (talktype-test--icons t
    (let* ((talktype-status-icons nil)
           (lighter (talktype-test--lighter-in-frame "api/deepgram-live")))
      (should-not (text-property-not-all 0 (length lighter) 'display nil lighter))
      (should (= created 0)))))

(ert-deftest talktype-test-status-icon-failures-keep-the-text ()
  (talktype-test--icons t
    (cl-letf (((symbol-function 'create-image)
               (lambda (&rest _) (error "Broken image"))))
      (should-not (text-property-not-all
                   0 9 'display nil
                   (talktype-test--lighter-in-frame "api/deepgram-live")))))
  (talktype-test--icons t
    (cl-letf (((symbol-function 'image-type-available-p) (lambda (_) nil)))
      (should-not (text-property-not-all
                   0 9 'display nil
                   (talktype-test--lighter-in-frame "api/deepgram-live")))))
  (talktype-test--icons t
    ;; A value set with setq, not Customize.
    (dolist (urls '(not-a-list (("" . "x")) ((nil . "x")) ((42 . "x"))))
      (let ((talktype-status-icon-urls urls))
        (should (equal (substring-no-properties
                        (talktype-test--lighter-in-frame "api/deepgram-live"))
                       " TT:DG/de"))))))

(ert-deftest talktype-test-status-icon-made-once ()
  (talktype-test--icons t
    (dotimes (_ 5) (talktype-test--lighter-in-frame "api/deepgram-live"))
    (should (= created 1))
    ;; No logo is remembered too: no file is looked for again.
    (cl-letf (((symbol-function 'file-readable-p)
               (let ((real (symbol-function 'file-readable-p)) (calls 0))
                 (lambda (file) (setq calls (1+ calls)) (should (< calls 3))
                   (funcall real file)))))
      (dotimes (_ 5) (talktype-test--lighter-in-frame "api/elevenlabs-live")))
    ;; Another height (another frame's font) is another image.
    (let ((talktype-status-icon-height 32))
      (talktype-test--lighter-in-frame "api/deepgram-live"))
    (should (= created 2))))

(ert-deftest talktype-test-status-never-goes-to-the-network ()
  (talktype-test--icons t
    (cl-letf (((symbol-function 'talktype--icon-download)
               (lambda (&rest _) (error "Network from the mode line")))
              ((symbol-function 'url-retrieve-synchronously)
               (lambda (&rest _) (error "Network from the mode line"))))
      (dolist (profile '("api/deepgram-live" "api/elevenlabs-live"
                         "mixed/nemotron-openai" "work/custom"))
        (talktype-test--lighter-in-frame profile))
      (talktype--status-text)))
  ;; Nor does their source name it: the defuns as talktype.el has them.
  (let ((wanted '(talktype--status-lighter talktype--status-text
                  talktype--status-short talktype--status-iconify
                  talktype--status-icon talktype--icon-file
                  talktype--icon-slug talktype--status-icons-wanted))
        (found nil))
    (with-temp-buffer
      (insert-file-contents (locate-library "talktype.el"))
      (condition-case nil
          (while t
            (let ((form (read (current-buffer))))
              (when (and (eq (car-safe form) 'defun) (memq (nth 1 form) wanted))
                (push (nth 1 form) found)
                (should-not (string-match-p
                             "(url-\\|(talktype--icon-download\\|(talktype-fetch-icons"
                             (format "%S" (nthcdr 2 form)))))))
        (end-of-file nil)))
    (should (= (length found) (length wanted)))))

(ert-deftest talktype-test-icon-type-refuses-css-variables ()
  "librsvg (2.52) draws nothing for a fill of var(--x): openai.com's
favicon.svg came out empty.  Such an SVG is refused, so the fetch says so."
  (should-not (talktype--icon-type
               (concat "<svg><style>:root { --fill: #000; }</style>"
                       "<path fill=\"var(--fill)\" d=\"M0 0h1\"/></svg>")))
  (should-not (talktype--icon-type
               "<svg><path style=\"fill: VAR( --x )\" d=\"M0 0h1\"/></svg>"))
  ;; In a <style> block, the form openai.com's favicon.svg had.
  (should-not (talktype--icon-type
               "<svg><style>path { fill:var(--x); }</style><path d=\"M0 0h1\"/></svg>"))
  ;; The same under a syntax table where : and ( are word characters.
  (with-temp-buffer
    (let ((table (make-syntax-table)))
      (modify-syntax-entry ?: "w" table)
      (modify-syntax-entry ?\( "w" table)
      (set-syntax-table table)
      (should-not (talktype--icon-type
                   "<svg><path style=\"fill:var(--x)\" d=\"M0 0h1\"/></svg>"))))
  ;; A name containing var, and fixed colours, are fine.
  (should (eq (talktype--icon-type
               "<svg><path id=\"variant\" fill=\"#000\" d=\"M0 0h1\"/></svg>")
              'svg)))

(ert-deftest talktype-test-default-icon-urls-are-https ()
  "Every default logo URL is https; OpenAI's is the PNG, not favicon.svg,
which needs CSS variables.  The type is not read from the URL (an avatar
URL has no extension): `talktype--icon-download' checks the content."
  (dolist (entry (default-value 'talktype-status-icon-urls))
    (should (string-prefix-p "https://" (cdr entry))))
  (should (equal (alist-get "OAI" (default-value 'talktype-status-icon-urls)
                            nil nil #'equal)
                 "https://openai.com/apple-icon.png"))
  ;; Every vendor abbreviation the defaults produce has a logo (#201,
  ;; #200), read from the abbreviations so a new vendor can't be missed.
  (dolist (rule (default-value 'talktype-status-abbreviations))
    (let ((short (cdr rule)))
      (unless (member short '("" "·stop"))
        (should (alist-get short (default-value 'talktype-status-icon-urls)
                           nil nil #'equal))))))

(ert-deftest talktype-test-fetch-icons-reports-an-svg-with-css-variables ()
  "A downloaded SVG using var( is reported as failed and not written."
  ;; Loaded first, or the first call would autoload url.el over the stub.
  (require 'url)
  (talktype-test--icons nil
    (let ((talktype-status-icon-urls '(("Mis" . "https://mis.example/favicon.svg")))
          (shown nil))
      (cl-letf (((symbol-function 'url-retrieve-synchronously)
                 (lambda (&rest _)
                   (let ((buffer (generate-new-buffer " *talktype-test-http*")))
                     (with-current-buffer buffer
                       (setq-local url-http-response-status 200)
                       (insert "HTTP/1.1 200 OK\r\nContent-Type: image/svg+xml\r\n\r\n"
                               "<svg><path fill=\"var(--x)\" d=\"M0 0h1\"/></svg>"))
                     buffer)))
                ((symbol-function 'message)
                 (lambda (format &rest args) (setq shown (apply #'format format args)))))
        (talktype-fetch-icons))
      (should (equal shown
                     "TalkType logos: none fetched; failed Mis (not a PNG or SVG image)"))
      (should-not (directory-files talktype-icon-directory nil "\\`Mis\\.")))))

(ert-deftest talktype-test-icon-type-takes-only-png-and-svg ()
  (should (eq (talktype--icon-type talktype-test--png) 'png))
  (should (eq (talktype--icon-type "<svg xmlns=\"x\"></svg>") 'svg))
  (should (eq (talktype--icon-type
               "<?xml version=\"1.0\"?>\n<svg width=\"1\"><g/></svg>\n") 'svg))
  (should (eq (talktype--icon-type "\357\273\277<svg></svg>") 'svg))
  ;; A DOCTYPE and comments before the root (review of #199).
  (should (eq (talktype--icon-type
               (concat "<?xml version=\"1.0\"?>\n"
                       "<!DOCTYPE svg PUBLIC \"-//W3C//DTD SVG 1.1//EN\" \"x.dtd\">\n"
                       "<!-- logo --><svg><foreignObject><html/></foreignObject></svg>"))
              'svg))
  ;; A site's HTML error page, even with an inline SVG, and an .ico.
  (should-not (talktype--icon-type "<!DOCTYPE html><html><svg></svg></html>"))
  (should-not (talktype--icon-type "<!-- x --><html><svg></svg>"))
  ;; Only a comment that names <svg>, and an SVG cut off.
  (should-not (talktype--icon-type "<!-- <svg> -->"))
  (should-not (talktype--icon-type "<svg><path d=\"M0 0"))
  ;; After the root XML allows comments and processing instructions,
  ;; nothing else (Devin on #199).
  (should (eq (talktype--icon-type
               "<svg><path d=\"M0 0h1\"/></svg>\n<!-- License: CC-BY -->\n<?pi x?>\n")
              'svg))
  (should-not (talktype--icon-type "<svg></svg><g/>"))
  (should-not (talktype--icon-type "<svg></svg><!-- open"))
  (should-not (talktype--icon-type "<svg><path d=\"M0 0\"/><!-- </svg> -->"))
  (should-not (talktype--icon-type "\0\0\1\0\1\0"))
  (should-not (talktype--icon-type ""))
  ;; A PNG: its signature alone, one cut off before IEND, no IHDR first.
  (should-not (talktype--icon-type "\211PNG\r\n\032\n"))
  (should-not (talktype--icon-type
               (substring talktype-test--png 0 (- (length talktype-test--png) 4))))
  (should-not (talktype--icon-type
               (concat (substring talktype-test--png 0 12) "XXXX"
                       (substring talktype-test--png 16)))))

(ert-deftest talktype-test-status-icon-only-at-a-whole-abbreviation ()
  ;; Full names (no rules) and names that only contain an abbreviation.
  (talktype-test--icons t
    (let ((talktype-status-abbreviations nil))
      (dolist (profile '("api/gemini-live" "api/DGx" "work/Misc" "work/211L"
                         "work/xOAI" "work/Pkg"))
        (let ((lighter (talktype-test--lighter-in-frame profile)))
          (should-not (text-property-not-all 0 (length lighter) 'display nil lighter)))))
    ;; Separated by anything but a letter or digit, it is one.
    (dolist (case '(("work/my-OAI-proxy" . 7) ("api/openai-after-stop" . 4)
                    ("work/x_DG" . 6)))
      (let ((talktype-status-abbreviations
             '(("-after-stop\\'" . "·stop") ("openai" . "OAI"))))
        (should (get-text-property (cdr case) 'display
                                   (talktype-test--lighter-in-frame (car case))))))))

(ert-deftest talktype-test-status-icons-follow-the-drawn-window-frame ()
  (talktype-test--icons t
    (let ((asked nil))
      (cl-letf (((symbol-function 'display-graphic-p)
                 (lambda (&optional frame) (push frame asked) t))
                ((symbol-function 'frame-char-height)
                 (lambda (&optional frame) (push frame asked) 16)))
        (let ((talktype-status-icon-height nil))
          (talktype-test--lighter-in-frame "api/deepgram-live")))
      (should asked)
      (should (cl-every (lambda (frame) (eq frame (window-frame))) asked)))))

(ert-deftest talktype-test-default-icon-directory ()
  (dolist (case `((nil . ,(expand-file-name "~/.cache/talktype/icons/"))
                  ("" . ,(expand-file-name "~/.cache/talktype/icons/"))
                  ("/var/cache/me" . "/var/cache/me/talktype/icons/")))
    (let ((process-environment (copy-sequence process-environment)))
      (setenv "XDG_CACHE_HOME" (car case))
      (should (equal (talktype--default-icon-directory) (cdr case))))))

(ert-deftest talktype-test-icon-slugs-never-collide ()
  (should (equal (talktype--icon-slug "11L") "11L"))
  (should (equal (talktype--icon-slug "Nem") "Nem"))
  (let ((slugs (mapcar #'talktype--icon-slug '("A-B" "a b" "a-b" "a/b" "a.b" "✦" "a%20b"))))
    (should (equal (length (delete-dups (copy-sequence slugs))) (length slugs)))
    (should-not (seq-some (lambda (slug) (string-match-p "[/.]" slug)) slugs))))

(ert-deftest talktype-test-icon-download-refuses-plain-http ()
  (cl-letf (((symbol-function 'url-retrieve-synchronously)
             (lambda (&rest _) (error "Must not be asked"))))
    (should (equal (cadr (should-error (talktype--icon-download "http://x.example/a.png")))
                   "not an https URL"))))

(ert-deftest talktype-test-fetch-icons-asks-each-url-once ()
  (talktype-test--icons t
    (let ((talktype-status-icon-urls
           '(("Nem" . "https://nv.example/logo.png")
             ("Pk" . "https://nv.example/logo.png")
             ("Mis" . "https://mis.example/gone")
             ("Gem" . "https://mis.example/gone")))
          (asked nil)
          (shown nil))
      (cl-letf (((symbol-function 'talktype--icon-download)
                 (lambda (url)
                   (push url asked)
                   (if (string-suffix-p "gone" url) (error "HTTP 404")
                     (cons 'png talktype-test--png))))
                ((symbol-function 'message)
                 (lambda (format &rest args) (setq shown (apply #'format format args)))))
        (talktype-fetch-icons))
      (should (equal (sort asked #'string<)
                     '("https://mis.example/gone" "https://nv.example/logo.png")))
      (should (equal shown
                     "TalkType logos: fetched Nem, Pk; failed Mis (HTTP 404), Gem (HTTP 404)"))
      (should (file-exists-p (expand-file-name "Pk.png" talktype-icon-directory))))))

(ert-deftest talktype-test-fetch-icons-flushes-emacs-image-cache ()
  (talktype-test--icons t
    (let ((talktype-status-icon-urls '(("DG" . "https://dg.example/icon.svg")))
          (flushed nil))
      (let ((old (get-text-property 4 'display
                                    (talktype-test--lighter-in-frame "api/deepgram-live"))))
        (should old)
        (cl-letf (((symbol-function 'talktype--icon-download)
                   (lambda (_) (cons 'svg "<svg><g/></svg>")))
                  ((symbol-function 'image-flush)
                   (lambda (spec &optional frame) (push (cons spec frame) flushed)))
                  ((symbol-function 'message) #'ignore))
          (talktype-fetch-icons))
        ;; Emacs's own cache of the decoded old file, on every frame.
        (should (equal flushed (list (cons old t))))))))

(ert-deftest talktype-test-reload-icons-sees-a-file-put-there-by-hand ()
  (talktype-test--icons t
    (should-not (get-text-property 4 'display
                                   (talktype-test--lighter-in-frame "api/elevenlabs-live")))
    (with-temp-file (expand-file-name "11L.svg" talktype-icon-directory)
      (insert "<svg></svg>"))
    ;; Remembered as no logo until reloaded: no file read at redisplay.
    (should-not (get-text-property 4 'display
                                   (talktype-test--lighter-in-frame "api/elevenlabs-live")))
    (cl-letf (((symbol-function 'image-flush) #'ignore))
      (talktype-reload-icons))
    (should (get-text-property 4 'display
                               (talktype-test--lighter-in-frame "api/elevenlabs-live")))))

(ert-deftest talktype-test-fetch-icons-writes-each-logo ()
  (talktype-test--icons t
    (let ((talktype-status-icon-urls
           '(("DG" . "https://dg.example/icon.png")
             ("11L" . "https://11l.example/icon.svg")
             ("Mis" . "https://mis.example/broken")))
          (asked nil)
          (shown nil))
      ;; Cache an image first: the fetch must forget it.
      (talktype-test--lighter-in-frame "api/deepgram-live")
      (should (= (hash-table-count talktype--status-icons) 1))
      (cl-letf (((symbol-function 'talktype--icon-download)
                 (lambda (url)
                   (push url asked)
                   (pcase url
                     ("https://dg.example/icon.png" (cons 'png talktype-test--png))
                     ("https://11l.example/icon.svg" (cons 'svg "<svg></svg>"))
                     (_ (error "HTTP 404")))))
                ((symbol-function 'message)
                 (lambda (format &rest args) (setq shown (apply #'format format args)))))
        (talktype-fetch-icons))
      (should (equal (length asked) 3))
      (should (equal shown "TalkType logos: fetched DG, 11L; failed Mis (HTTP 404)"))
      ;; dg.svg gave way to the new dg.png; no partial file is left.
      (should (equal (sort (directory-files talktype-icon-directory nil "\\`[^.]") #'string<)
                     '("11L.svg" "DG.png" "Nem.svg" "OAI.png")))
      (should (equal (with-temp-buffer
                       (set-buffer-multibyte nil)
                       (insert-file-contents-literally
                        (expand-file-name "DG.png" talktype-icon-directory))
                       (buffer-string))
                     talktype-test--png))
      (should (= (hash-table-count talktype--status-icons) 0))
      (should (eq (plist-get (cdr (get-text-property
                                   4 'display
                                   (talktype-test--lighter-in-frame "api/deepgram-live")))
                             :type)
                  'png)))))

(ert-deftest talktype-test-fetch-icons-keeps-the-old-logo-on-failure ()
  (talktype-test--icons t
    (let ((talktype-status-icon-urls '(("DG" . "https://dg.example/icon.png"))))
      (cl-letf (((symbol-function 'talktype--icon-download)
                 (lambda (_) (error "not a PNG or SVG image")))
                ((symbol-function 'message) #'ignore))
        (talktype-fetch-icons))
      (should (file-exists-p (expand-file-name "DG.svg" talktype-icon-directory))))))

;;; Logos on a white square, drawn without it (#210)

(defconst talktype-test--real-png
  (base64-decode-string
   (concat "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8"
           "z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="))
  "A whole 1x1 PNG that librsvg decodes.")

(defmacro talktype-test--mode-line (background foreground &rest body)
  "Run BODY with logos for OAI (listed) and Gem (not), both real PNGs,
under a mode line of BACKGROUND and FOREGROUND."
  (declare (indent 2))
  `(talktype-test--icons t
     (dolist (name '("OAI.png" "Gem.png"))
       (let ((coding-system-for-write 'no-conversion))
         (write-region talktype-test--real-png nil
                       (expand-file-name name talktype-icon-directory) nil 'silent)))
     (let ((talktype-status-icon-style 'adapt)
           (talktype-status-icon-light-background '("OAI" "SM")))
       (cl-letf (((symbol-function 'face-background)
                  (lambda (&rest _) ,background))
                 ((symbol-function 'face-foreground)
                  (lambda (&rest _) ,foreground)))
         ,@body))))

(defun talktype-test--logo (profile)
  "The image the lighter shows for PROFILE's first abbreviation."
  (get-text-property 4 'display (talktype-test--lighter-in-frame profile)))

(defun talktype-test--matrix (image)
  "The feColorMatrix values of IMAGE's SVG data, as numbers, or nil."
  (let ((data (plist-get (cdr image) :file)))
    (and (eq (plist-get (cdr image) :type) 'svg)
         (string-match "values=\"\\([^\"]*\\)\"" data)
         (mapcar #'string-to-number (split-string (match-string 1 data))))))

(defun talktype-test--close (a b)
  (and (= (length a) (length b))
       (cl-every (lambda (x y) (< (abs (- x y)) 1e-3)) a b)))

(ert-deftest talktype-test-logo-on-a-dark-mode-line-lightened-toward-the-foreground ()
  (talktype-test--mode-line "#161a1d" "#ffcc00"
    (let ((image (talktype-test--logo "api/openai-live")))
      (should (eq (plist-get (cdr image) :type) 'svg))
      (should (equal (plist-get (cdr image) :height) 16))
      (should (eq (plist-get (cdr image) :ascent) 'center))
      ;; fg = (1 .8 0): each RGB row r - f*(l.rgb) + f, alpha -r-g-b+3a.
      (should (talktype-test--close
               (talktype-test--matrix image)
               '(0.7874 -0.7152 -0.0722 0 1
                 -0.17008 0.42784 -0.05776 0 0.8
                 0 0 1 0 0
                 -1 -1 -1 3 0)))
      (should (string-match-p
               (regexp-quote (concat "data:image/png;base64,"
                                     (base64-encode-string talktype-test--real-png t)))
               (plist-get (cdr image) :file))))))

(ert-deftest talktype-test-logo-on-a-light-mode-line-loses-only-the-white ()
  ;; Lavender: light, but the white square would show on it.
  (talktype-test--mode-line "#c8b4e6" "#000000"
    (should (talktype-test--close
             (talktype-test--matrix (talktype-test--logo "api/openai-live"))
             '(1 0 0 0 0  0 1 0 0 0  0 0 1 0 0  -1 -1 -1 3 0)))))

(ert-deftest talktype-test-logo-unlisted-or-original-is-the-file ()
  (talktype-test--mode-line "#161a1d" "#ffffff"
    ;; Gem is not listed: the PNG itself.
    (let ((talktype-status-abbreviations '(("gemini" . "Gem"))))
      (let ((image (talktype-test--logo "api/gemini-live")))
        (should (eq (plist-get (cdr image) :type) 'png))
        (should (equal (plist-get (cdr image) :file)
                       (expand-file-name "Gem.png" talktype-icon-directory)))))
    (let ((talktype-status-icon-style 'original))
      (should (eq (plist-get (cdr (talktype-test--logo "api/openai-live")) :type)
                  'png))))
  ;; A background Emacs can't name: as it is.
  (talktype-test--mode-line nil "#ffffff"
    (should (eq (plist-get (cdr (talktype-test--logo "api/openai-live")) :type) 'png)))
  ;; A listed SVG has no pixel size to wrap: as it is.
  (talktype-test--mode-line "#161a1d" "#ffffff"
    (let ((talktype-status-icon-light-background '("DG")))
      (should (eq (plist-get (cdr (talktype-test--logo "api/deepgram-live")) :type)
                  'svg))
      (should-not (talktype-test--matrix (talktype-test--logo "api/deepgram-live"))))))

(ert-deftest talktype-test-logo-dark-without-a-foreground-lightens-toward-white ()
  (talktype-test--mode-line "#000000" nil
    (should (talktype-test--close
             (seq-take (talktype-test--matrix (talktype-test--logo "api/openai-live")) 5)
             '(0.7874 -0.7152 -0.0722 0 1)))))

(ert-deftest talktype-test-mode-line-colours-read ()
  ;; #RRGGBB exactly, though a text terminal would round it to its own.
  (should (talktype-test--close (talktype--color-rgb "#161A1d")
                                (list (/ 22 255.0) (/ 26 255.0) (/ 29 255.0))))
  (should (equal (talktype--color-rgb "black") '(0.0 0.0 0.0)))
  (dolist (none '(nil "unspecified-bg" "unspecified-fg" "no-such-colour" 42))
    (should-not (talktype--color-rgb none))))

(ert-deftest talktype-test-logo-remade-after-a-theme-change ()
  (talktype-test--mode-line "#161a1d" "#ffffff"
    (talktype-test--logo "api/openai-live")
    (talktype-test--logo "api/openai-live")
    (should (= created 1))
    ;; Another theme: other colours, another image without any hook.
    (cl-letf (((symbol-function 'face-background) (lambda (&rest _) "#fafafa")))
      (should (talktype-test--close
               (talktype-test--matrix (talktype-test--logo "api/openai-live"))
               '(1 0 0 0 0  0 1 0 0 0  0 0 1 0 0  -1 -1 -1 3 0))))
    (should (= created 2))
    ;; A theme switch empties the cache: the same colours are made again.
    (talktype--status-theme-changed 'some-theme)
    (talktype-test--logo "api/openai-live")
    (should (= created 3))))

(ert-deftest talktype-test-mode-follows-theme-changes ()
  (skip-unless (boundp 'enable-theme-functions))
  (talktype-test--status
    (talktype-mode 1)
    (unwind-protect
        (progn
          (should (memq #'talktype--status-theme-changed enable-theme-functions))
          (should (memq #'talktype--status-theme-changed disable-theme-functions)))
      (talktype-mode -1))
    (should-not (memq #'talktype--status-theme-changed enable-theme-functions))
    (should-not (memq #'talktype--status-theme-changed disable-theme-functions))))

(defun talktype-test--logo-svg ()
  "The SVG data the lighter makes for OAI under a dark mode line."
  (talktype-test--mode-line "#161a1d" "#bbc2cf"
    (plist-get (cdr (talktype-test--logo "api/openai-live")) :file)))

(ert-deftest talktype-test-logo-wrapper-is-valid-svg ()
  (let ((data (talktype-test--logo-svg)))
    (should (string-prefix-p "<svg " data))
    (when (fboundp 'libxml-parse-xml-region)
      (with-temp-buffer
        (insert data)
        (let ((root (libxml-parse-xml-region (point-min) (point-max))))
          (should (eq (car root) 'svg))
          (should (equal (cdr (assq 'width (nth 1 root))) "1")))))
    (when (image-type-available-p 'svg)
      (should (eq (car (create-image data 'svg t :height 16 :ascent 'center))
                  'image)))))

(ert-deftest talktype-test-logo-wrapper-renders ()
  "librsvg draws the wrapper; CI (TALKTYPE_REQUIRE_E2E) has rsvg-convert."
  (let ((rsvg (executable-find "rsvg-convert")))
    (if (getenv "TALKTYPE_REQUIRE_E2E")
        (should rsvg)
      (skip-unless rsvg))
    (let ((in (make-temp-file "talktype-logo" nil ".svg"))
          (out (make-temp-file "talktype-logo" nil ".png")))
      (unwind-protect
          (progn
            (with-temp-file in (insert (talktype-test--logo-svg)))
            (should (eq 0 (call-process rsvg nil nil nil "-o" out in)))
            (should (eq (talktype--icon-type
                         (with-temp-buffer
                           (set-buffer-multibyte nil)
                           (insert-file-contents-literally out)
                           (buffer-string)))
                        'png)))
        (delete-file in)
        (delete-file out)))))

(ert-deftest talktype-test-logo-not-wrapped-from-a-cut-off-png ()
  (talktype-test--mode-line "#161a1d" "#ffffff"
    (let ((coding-system-for-write 'no-conversion))
      (write-region (substring talktype-test--real-png 0 -4) nil
                    (expand-file-name "OAI.png" talktype-icon-directory) nil 'silent))
    (should (eq (plist-get (cdr (talktype-test--logo "api/openai-live")) :type)
                'png))))

(ert-deftest talktype-test-logo-colours-of-the-drawn-mode-line ()
  (skip-unless (facep 'mode-line-active))
  (let ((asked nil))
    (cl-letf (((symbol-function 'face-background)
               (lambda (face &rest _) (push face asked) "#000000"))
              ((symbol-function 'face-foreground)
               (lambda (face &rest _) (push face asked) "#ffffff")))
      (let ((talktype--status-matrices (make-hash-table :test #'equal))
            (talktype-status-icon-style 'adapt)
            (talktype-status-icon-light-background '("OAI")))
        (cl-letf (((symbol-function 'mode-line-window-selected-p) (lambda () t)))
          (talktype--status-icon-matrix "OAI"))
        (should (equal (delete-dups asked) '(mode-line-active)))
        (setq asked nil)
        (cl-letf (((symbol-function 'mode-line-window-selected-p) (lambda () nil)))
          (talktype--status-icon-matrix "OAI"))
        (should (equal (delete-dups asked) '(mode-line-inactive)))))))

(ert-deftest talktype-test-logo-matrix-worked-out-once-per-colours ()
  (talktype-test--mode-line "#161a1d" "#ffffff"
    (let ((worked 0)
          (real (symbol-function 'talktype--icon-matrix)))
      (cl-letf (((symbol-function 'talktype--icon-matrix)
                 (lambda (&rest args) (setq worked (1+ worked)) (apply real args))))
        (dotimes (_ 5) (talktype-test--logo "api/openai-live"))
        (should (= worked 1))
        (talktype-reload-icons)
        (talktype-test--logo "api/openai-live")
        (should (= worked 2))))))

(ert-deftest talktype-test-logo-dark-and-light-at-the-middle ()
  ;; Luminance of the sRGB values: #808080 is 0.502, light; #7f7f7f dark.
  (should (string-prefix-p "1 0 0 0 0" (talktype--icon-matrix "#808080" "#000000")))
  (should (string-prefix-p "0.7874" (talktype--icon-matrix "#7f7f7f" "#ffffff"))))

(ert-deftest talktype-test-light-background-logos-have-default-urls ()
  (dolist (abbreviation (default-value 'talktype-status-icon-light-background))
    (should (alist-get abbreviation (default-value 'talktype-status-icon-urls)
                       nil nil #'equal)))
  (should (equal (default-value 'talktype-status-icon-light-background)
                 '("11L" "OAI" "SM" "Snx" "AAI" "Nem" "Pk")))
  (should (eq (default-value 'talktype-status-icon-style) 'adapt)))

(ert-deftest talktype-test-assemblyai-and-gladia-logos ()
  (let ((urls (default-value 'talktype-status-icon-urls)))
    (should (equal (alist-get "AAI" urls nil nil #'equal)
                   "https://avatars.githubusercontent.com/u/24515738?s=128"))
    (should (equal (alist-get "Gla" urls nil nil #'equal)
                   "https://www.gladia.io/favicon.svg"))
    ;; Gladia's mark is a white mark on a dark square: not a light background.
    (should-not (member "Gla" (default-value 'talktype-status-icon-light-background)))
    (should (member "AAI" (default-value 'talktype-status-icon-light-background)))
    (dolist (abbreviation '("AAI" "Gla"))
      (should (string-prefix-p "https://" (alist-get abbreviation urls nil nil #'equal)))
      ;; The file name comes from the abbreviation, never from the URL's query.
      (should (equal (talktype--icon-slug abbreviation) abbreviation)))))

(ert-deftest talktype-test-icon-download-takes-a-url-with-a-query ()
  (let ((png (concat "\211PNG\r\n\032\n\0\0\0\rIHDR" (make-string 20 0)
                     "IEND\256B`\202")))
    (cl-letf (((symbol-function 'url-retrieve-synchronously)
               (lambda (url &rest _)
                 (should (equal url "https://avatars.githubusercontent.com/u/24515738?s=128"))
                 (with-current-buffer (generate-new-buffer " *icon*")
                   (set-buffer-multibyte nil)
                   (insert "HTTP/1.1 200 OK\r\n\r\n" png)
                   (setq-local url-http-response-status 200)
                   (current-buffer)))))
      (should (eq (car (talktype--icon-download
                        "https://avatars.githubusercontent.com/u/24515738?s=128"))
                  'png)))))

(ert-deftest talktype-test-icon-download-refuses-other-content-for-any-url ()
  "The type is decided by the content, whatever the URL ends in."
  (dolist (url '("https://x.example/logo.png"
                 "https://x.example/u/1?s=128"))
    (dolist (body '("<!DOCTYPE html><html>nope</html>" "\0\0\1\0\1\0"))
      (cl-letf (((symbol-function 'url-retrieve-synchronously)
                 (lambda (&rest _)
                   (with-current-buffer (generate-new-buffer " *icon*")
                     (set-buffer-multibyte nil)
                     (insert "HTTP/1.1 200 OK\r\n\r\n" body)
                     (setq-local url-http-response-status 200)
                     (current-buffer)))))
        (should (equal (cadr (should-error (talktype--icon-download url)))
                       "not a PNG or SVG image"))))))

;;; The tail's colour (#258)

(defun talktype-test--luminance (hex)
  "WCAG relative luminance of the #RRGGBB colour HEX."
  (let ((channels (mapcar (lambda (c)
                            (if (<= c 0.03928) (/ c 12.92)
                              (expt (/ (+ c 0.055) 1.055) 2.4)))
                          (talktype--color-rgb hex))))
    (+ (* 0.2126 (nth 0 channels)) (* 0.7152 (nth 1 channels))
       (* 0.0722 (nth 2 channels)))))

(defun talktype-test--contrast (a b)
  (let ((la (talktype-test--luminance a)) (lb (talktype-test--luminance b)))
    (/ (+ (max la lb) 0.05) (+ (min la lb) 0.05))))

(defun talktype-test--between (colour a b)
  "Non-nil if every channel of COLOUR lies between those of A and B."
  (cl-every (lambda (c x y) (<= (- (min x y) 0.003) c (+ (max x y) 0.003)))
            (talktype--color-rgb colour) (talktype--color-rgb a)
            (talktype--color-rgb b)))

(ert-deftest talktype-test-tail-colour-dark-theme ()
  ;; doom-henna's default face: the old shadow was 1.2:1.
  (let ((colour (talktype--tail-color "#bbc2cf" "#21272e" 0.5)))
    (should (stringp colour))
    (should (> (talktype-test--contrast colour "#21272e") 3.0))
    (should (talktype-test--between colour "#bbc2cf" "#21272e"))))

(ert-deftest talktype-test-tail-colour-light-theme ()
  (let ((colour (talktype--tail-color "#202020" "#fafafa" 0.5)))
    (should (> (talktype-test--contrast colour "#fafafa") 3.0))
    (should (talktype-test--between colour "#202020" "#fafafa"))))

(ert-deftest talktype-test-tail-colour-share ()
  (should (equal (talktype--tail-color "#ffffff" "#000000" 1.0) "#ffffff"))
  (should (equal (talktype--tail-color "#ffffff" "#000000" 0.0) "#000000"))
  ;; A share outside 0..1 is clamped.
  (should (equal (talktype--tail-color "#ffffff" "#000000" 7) "#ffffff")))

(ert-deftest talktype-test-tail-colour-unspecified ()
  (dolist (none '(nil "unspecified-fg" "unspecified-bg" "no-such-colour" 42))
    (should-not (talktype--tail-color none "#000000" 0.5))
    (should-not (talktype--tail-color "#ffffff" none 0.5)))
  (should-not (talktype--tail-color "#ffffff" "#000000" "half"))
  (should-not (talktype--tail-color "#ffffff" "#000000" nil)))

(defmacro talktype-test--tail-face (fg bg &rest body)
  "Run BODY with a fresh `talktype-tentative' under a default face FG on BG."
  (declare (indent 2))
  `(let ((saved-spec (get 'talktype-tentative 'face-override-spec))
         (saved-theme (get 'talktype-tentative 'theme-face))
         (talktype--tail-applied nil)
         (talktype-tail-blend 0.5))
     (unwind-protect
         (progn
           (face-spec-set 'talktype-tentative nil 'face-override-spec)
           (put 'talktype-tentative 'theme-face nil)
           (cl-letf (((symbol-function 'face-attribute)
                      (let ((real (symbol-function 'face-attribute)))
                        (lambda (face attr &rest more)
                          (if (and (eq face 'default) (eq attr :foreground))
                              ,fg
                            (if (and (eq face 'default) (eq attr :background))
                                ,bg
                              (apply real face attr more)))))))
             ,@body))
       (face-spec-set 'talktype-tentative saved-spec 'face-override-spec)
       (put 'talktype-tentative 'theme-face saved-theme))))

(defun talktype-test--spec-colour ()
  (plist-get (cdar (get 'talktype-tentative 'face-override-spec))
             :foreground))

(ert-deftest talktype-test-tail-face-gets-the-blend ()
  (talktype-test--tail-face "#bbc2cf" "#21272e"
    (talktype--tail-update)
    (should (equal (talktype-test--spec-colour)
                   (talktype--tail-color "#bbc2cf" "#21272e" 0.5)))
    (should (eq (plist-get (cdar (get 'talktype-tentative 'face-override-spec))
                           :slant)
                'italic))))

(ert-deftest talktype-test-tail-face-follows-a-theme-switch ()
  (talktype-test--tail-face "#bbc2cf" "#21272e"
    (talktype--tail-update)
    (let ((dark (talktype-test--spec-colour)))
      (cl-letf (((symbol-function 'face-attribute)
                 (let ((outer (symbol-function 'face-attribute)))
                   (lambda (face attr &rest more)
                     (cond ((not (eq face 'default))
                            (apply outer face attr more))
                           ((eq attr :foreground) "#202020")
                           (t "#fafafa"))))))
        (talktype--tail-theme-changed 'light)
        (should (equal (talktype-test--spec-colour)
                       (talktype--tail-color "#202020" "#fafafa" 0.5)))
        (should-not (equal (talktype-test--spec-colour) dark))))))

(ert-deftest talktype-test-tail-face-blend-option ()
  (talktype-test--tail-face "#ffffff" "#000000"
    (let ((talktype-tail-blend 1.0))
      (talktype--tail-update)
      (should (equal (talktype-test--spec-colour) "#ffffff")))))

(ert-deftest talktype-test-tail-face-unspecified-falls-back ()
  (talktype-test--tail-face "unspecified-fg" "unspecified-bg"
    (talktype--tail-update)
    (let ((spec (cdar (get 'talktype-tentative 'face-override-spec))))
      (should-not (plist-get spec :foreground))
      (should (eq (plist-get spec :inherit) 'shadow))
      (should (eq (plist-get spec :slant) 'italic)))))

(ert-deftest talktype-test-tail-face-fallback-drops-an-old-colour ()
  (talktype-test--tail-face "#bbc2cf" "#21272e"
    (talktype--tail-update)
    (should (talktype-test--spec-colour))
    (cl-letf (((symbol-function 'face-attribute)
               (lambda (&rest _) "unspecified-fg")))
      (talktype--tail-update))
    (should-not (talktype-test--spec-colour))))

(ert-deftest talktype-test-tail-face-themed-is-left-alone ()
  (talktype-test--tail-face "#bbc2cf" "#21272e"
    (put 'talktype-tentative 'theme-face
         '((user ((t :foreground "blue")))))
    (talktype--tail-update)
    (should-not (get 'talktype-tentative 'face-override-spec))))

(ert-deftest talktype-test-tail-face-user-attribute-is-left-alone ()
  (talktype-test--tail-face "#bbc2cf" "#21272e"
    (cl-letf (((symbol-function 'face-attribute)
               (let ((outer (symbol-function 'face-attribute)))
                 (lambda (face attr &rest more)
                   (if (eq face 'talktype-tentative)
                       "red"
                     (apply outer face attr more))))))
      (talktype--tail-update)
      (should-not (get 'talktype-tentative 'face-override-spec)))))

(ert-deftest talktype-test-tail-face-user-spec-is-left-alone ()
  ;; Something else wrote the override spec: not ours, so not replaced.
  (talktype-test--tail-face "#bbc2cf" "#21272e"
    (put 'talktype-tentative 'face-override-spec '((t :foreground "green")))
    (talktype--tail-update)
    (should (equal (talktype-test--spec-colour) "green"))))

(ert-deftest talktype-test-tail-hooks-while-a-dictation-is-open ()
  (skip-unless (boundp 'enable-theme-functions))
  (with-temp-buffer
    (let ((window (selected-window)))
      (set-window-buffer window (current-buffer))
      (should-not (memq #'talktype--tail-theme-changed enable-theme-functions))
      (talktype-begin)
      (unwind-protect
          (progn
            (should (memq #'talktype--tail-theme-changed enable-theme-functions))
            (should (memq #'talktype--tail-theme-changed
                          disable-theme-functions)))
        (talktype-end))
      (should-not (memq #'talktype--tail-theme-changed enable-theme-functions))
      (should-not (memq #'talktype--tail-theme-changed
                        disable-theme-functions)))))

;; Transcribing a file (#263)

(defun talktype-test--file-with-script (script &optional setup)
  "Run `talktype-transcribe-file' on a file with SCRIPT as the command.
SETUP runs in the buffer after the command started and before it ends.
Return (BUFFER-TEXT MESSAGES ARGS), once the process has ended."
  (let* ((command (make-temp-file "talktype-file-" nil ".sh" script))
         (audio (make-temp-file "talktype-audio-" nil ".wav"))
         (talktype-command command)
         (messages nil)
         process)
    (unwind-protect
        (progn
          (set-file-modes command #o700)
          (with-temp-buffer
            (buffer-enable-undo)
            (insert "before  after")
            (goto-char 8)
            (cl-letf* ((make (symbol-function 'make-process))
                       ((symbol-function 'make-process)
                        (lambda (&rest args) (setq process (apply make args))))
                       ((symbol-function 'message)
                        (lambda (format-string &rest args)
                          (push (apply #'format format-string args) messages))))
              (talktype-transcribe-file audio)
              (when setup (funcall setup))
              (while (process-live-p process)
                (accept-process-output process 0.1))
              (accept-process-output nil 0.1))
            (list (buffer-string) (nreverse messages) audio (point))))
      (delete-file command)
      (delete-file audio))))

(ert-deftest talktype-test-transcribe-file-runs-the-command-with-the-file ()
  (let ((talktype-command "my-talktype") args)
    (cl-letf (((symbol-function 'make-process)
               (lambda (&rest plist) (setq args plist) nil))
              ((symbol-function 'message) #'ignore))
      (talktype-transcribe-file "/tmp/a b.mp3"))
    (should (equal (plist-get args :command)
                   '("my-talktype" "--file" "/tmp/a b.mp3")))
    (should (plist-get args :noquery))
    (should (eq (plist-get args :sentinel) #'talktype--file-sentinel))
    (kill-buffer (plist-get args :buffer))
    (kill-buffer (plist-get args :stderr))))

(ert-deftest talktype-test-transcribe-file-inserts-the-text-at-point ()
  (let ((result (talktype-test--file-with-script
                 "#!/bin/sh\necho \"progress\" >&2\nprintf 'hello world\\n'\n")))
    (should (equal (nth 0 result) "before hello world after"))
    (should (member (format "TalkType: inserted the text of %s" (nth 2 result))
                    (nth 1 result)))
    (should (= (nth 3 result) 19))
    (should (string-match-p "transcribing" (car (nth 1 result))))))

(ert-deftest talktype-test-transcribe-file-inserts-where-point-was-started ()
  (let ((result (talktype-test--file-with-script
                 "#!/bin/sh\nsleep 0.2\nprintf 'X'\n"
                 (lambda () (goto-char (point-min))))))
    ;; Point moved to the start meanwhile; the text goes where it was asked.
    (should (equal (nth 0 result) "before X after"))
    (should (= (nth 3 result) 1))))

(ert-deftest talktype-test-transcribe-file-is-one-undo-step ()
  (with-temp-buffer
    (buffer-enable-undo)
    (insert "ab")
    (undo-boundary)
    (goto-char 2)
    (let* ((command (make-temp-file "talktype-file-" nil ".sh"
                                    "#!/bin/sh\nprintf 'one two three'\n"))
           (talktype-command command)
           process)
      (unwind-protect
          (progn
            (set-file-modes command #o700)
            (cl-letf* ((make (symbol-function 'make-process))
                       ((symbol-function 'make-process)
                        (lambda (&rest args) (setq process (apply make args))))
                       ((symbol-function 'message) #'ignore))
              (talktype-transcribe-file command)
              (while (process-live-p process)
                (accept-process-output process 0.1))
              (accept-process-output nil 0.1))
            (should (equal (buffer-string) "aone two threeb"))
            (undo-boundary)
            (primitive-undo 1 (cdr buffer-undo-list))
            (should (equal (buffer-string) "ab")))
        (delete-file command)))))

(ert-deftest talktype-test-transcribe-file-shows-the-error-and-inserts-nothing ()
  (let ((result (talktype-test--file-with-script
                 "#!/bin/sh\necho 'Error: a.mp3 can not be read' >&2\nexit 1\n")))
    (should (equal (nth 0 result) "before  after"))
    (should (string-match-p "failed: Error: a.mp3 can not be read"
                            (car (last (nth 1 result)))))))

(ert-deftest talktype-test-transcribe-file-without-text-says-so ()
  (let ((result (talktype-test--file-with-script "#!/bin/sh\nexit 0\n")))
    (should (equal (nth 0 result) "before  after"))
    (should (string-match-p "no speech heard" (car (last (nth 1 result)))))))

(ert-deftest talktype-test-transcribe-file-cant-start-is-a-user-error ()
  (let ((talktype-command "talktype-does-not-exist-263"))
    (cl-letf (((symbol-function 'message) #'ignore))
      (should-error (talktype-transcribe-file "/tmp/a.wav") :type 'user-error))))

(ert-deftest talktype-test-transcribe-file-into-a-read-only-buffer-says-so ()
  (let ((result (talktype-test--file-with-script
                 "#!/bin/sh\nprintf 'text'\n"
                 (lambda () (setq buffer-read-only t)))))
    (should (equal (nth 0 result) "before  after"))
    (should (string-match-p "can't insert" (car (last (nth 1 result)))))))

;; Dictating from Emacs (#274)

(defun talktype-test--dictate-with-script (script fn)
  "Call FN with a script SCRIPT as `talktype-ctl-command' and a fake server.
Return (MESSAGES ARGS), ARGS being the script's command line."
  (let* ((command (make-temp-file "talktype-ctl-" nil ".sh" script))
         (log (make-temp-file "talktype-ctl-log-"))
         (talktype-ctl-command command)
         (process-environment (cons (concat "TT_LOG=" log) process-environment))
         (messages nil)
         process)
    (unwind-protect
        (progn
          (set-file-modes command #o700)
          (cl-letf* ((make (symbol-function 'make-process))
                     ((symbol-function 'make-process)
                      (lambda (&rest args) (setq process (apply make args))))
                     ((symbol-function 'talktype--server-socket)
                      (lambda () "/run/user/1000/emacs/server"))
                     ((symbol-function 'message)
                      (lambda (format-string &rest args)
                        (push (apply #'format format-string args) messages))))
            (funcall fn)
            (while (process-live-p process)
              (accept-process-output process 0.1))
            (accept-process-output nil 0.1))
          (list (nreverse messages)
                (with-temp-buffer (insert-file-contents log)
                                  (split-string (string-trim (buffer-string)) " "))))
      (delete-file command)
      (delete-file log))))

(ert-deftest talktype-test-dictate-toggles-with-the-servers-socket ()
  (let ((result (talktype-test--dictate-with-script
                 "#!/bin/sh\necho \"$@\" > \"$TT_LOG\"\necho '{\"ok\": true, \"state\": \"recording\"}'\n"
                 #'talktype-dictate)))
    (should (equal (nth 1 result)
                   '("toggle" "--emacs" "/run/user/1000/emacs/server")))
    (should (equal (nth 0 result) '("TalkType: recording...")))))

(ert-deftest talktype-test-dictate-stop-sends-stop ()
  (let ((result (talktype-test--dictate-with-script
                 "#!/bin/sh\necho \"$@\" > \"$TT_LOG\"\necho '{\"ok\": true, \"state\": \"transcribing\"}'\n"
                 #'talktype-dictate-stop)))
    (should (equal (nth 1 result) '("stop")))
    (should (equal (nth 0 result) '("TalkType: transcribing")))))

(ert-deftest talktype-test-dictate-shows-the-daemons-refusal ()
  (let ((result (talktype-test--dictate-with-script
                 "#!/bin/sh\necho \"$@\" > \"$TT_LOG\"\necho '{\"ok\": false, \"error\": \"busy (transcribing)\"}'\nexit 1\n"
                 #'talktype-dictate)))
    (should (equal (nth 0 result) '("TalkType: busy (transcribing)")))))

(ert-deftest talktype-test-dictate-says-when-the-daemon-is-not-running ()
  (let ((result (talktype-test--dictate-with-script
                 "#!/bin/sh\necho \"$@\" > \"$TT_LOG\"\necho 'talktype-ctl: TalkType is not running (no control socket)' >&2\nexit 1\n"
                 #'talktype-dictate)))
    (should (string-match-p "not running" (car (nth 0 result))))))

(ert-deftest talktype-test-dictate-needs-a-socket-server ()
  (cl-letf (((symbol-function 'talktype--server-socket) (lambda () nil)))
    (should-error (talktype-dictate) :type 'user-error)))

(ert-deftest talktype-test-dictate-missing-command-is-a-user-error ()
  (let ((talktype-ctl-command "/nonexistent/talktype-ctl"))
    (cl-letf (((symbol-function 'talktype--server-socket)
               (lambda () "/run/user/1000/emacs/server")))
      (should-error (talktype-dictate) :type 'user-error))))
